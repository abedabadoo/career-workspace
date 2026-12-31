"""Independent, opt-in board discovery with persistent source outcomes."""
from __future__ import annotations

from datetime import datetime, timedelta
import logging
import sqlite3
import threading
import time

import httpx

from career_core.discovery import BoardReadError, GreenhouseProvider, SourceResult, SourceSpec, configured_sources, provider_for
from career_core.fit_context import location_compatibility, occupation_conflict, role_relation
from career_core.postings import JobPosting, utc_now
from career_core.profile import ApplicantProfile, SearchPreferences
from career_core.workspace import RevisionConflict, Workspace, WorkspaceError
from . import VERSION


_PROBLEM_STATES = {"blocked", "error", "partial", "unavailable"}
_DATE_CHECK_LIMIT = 8
_LOGGER = logging.getLogger(__name__)


def _timestamp(value) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _targets(profile: ApplicantProfile, preferences: SearchPreferences) -> list[str]:
    track = next((item for item in profile.tracks if item.id == profile.active_track_id), None)
    return track.target_titles if track and track.target_titles else preferences.target_titles


def _candidate_fit(workspace: Workspace, posting: JobPosting, profile: ApplicantProfile, preferences: SearchPreferences):
    targets = _targets(profile, preferences)
    if location_compatibility(posting, preferences)[0] == "excluded":
        return False, None, "location"
    if occupation_conflict(posting.title, targets):
        return False, None, "occupation"
    title_fit = max((role_relation(posting.title, target) for target in targets), default=1.0)
    fit = workspace.assess_posting(posting, profile, preferences)
    if fit.eligibility == "excluded":
        return False, fit, "occupation"
    if targets and title_fit < 0.4 and (fit.score is None or fit.score < 60):
        return False, fit, "target"
    if fit.score is not None and fit.score < preferences.minimum_fit:
        return False, fit, "minimum_fit"
    return True, fit, None


class DiscoveryMonitor:
    def __init__(self, workspace: Workspace, *, client_factory=None, provider_factory=provider_for):
        self.workspace = workspace
        self._client_factory = client_factory or self._client
        self._provider_factory = provider_factory
        self._lock = threading.Lock()
        self._run_lock = threading.Lock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._cancel = threading.Event()
        self._pending = False
        self._automatic = False
        self._running = False
        self._active: str | None = None
        self._generation = 0
        self._total = 0
        self._processed = 0
        self._thread: threading.Thread | None = None
        self.on_complete = None

    def _client(self):
        last_request: dict[str, float] = {}

        def throttle(request):
            host = request.url.host
            delay = 0.3 - (time.monotonic() - last_request.get(host, 0))
            if delay > 0 and self._cancel.wait(delay):
                raise httpx.RequestError("Search cancelled", request=request)
            if self._cancel.is_set() or self._stop.is_set():
                raise httpx.RequestError("Search cancelled", request=request)
            last_request[host] = time.monotonic()

        return httpx.Client(timeout=httpx.Timeout(10, connect=5), follow_redirects=False, trust_env=False,
                            headers={"User-Agent": f"CareerWorkspace/{VERSION}", "Accept": "application/json"},
                            event_hooks={"request": [throttle]})

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._cancel.clear()
        self._thread = threading.Thread(target=self._loop, name="job-board-monitor", daemon=True)
        self._thread.start()

    def close(self):
        self._stop.set()
        self._cancel.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=12)

    def preferences_changed(self):
        # Pausing monitoring stops an automatic cycle between requests. A
        # manual search remains cancellable with its own explicit control.
        if not self.workspace.preferences().monitoring_enabled:
            with self._lock:
                if self._running and self._automatic:
                    self._cancel.set()
        self._wake.set()

    def request_search(self) -> bool:
        if not configured_sources(self.workspace.preferences()):
            raise WorkspaceError("Add a public employer board in Settings before starting a search.")
        with self._lock:
            if self._running or self._pending:
                return False
            self._pending = True
        self._wake.set()
        return True

    def cancel(self):
        with self._lock:
            self._pending = False
            if self._running:
                self._cancel.set()

    @staticmethod
    def _next_allowed(source: SourceSpec, saved: dict[str, dict]) -> datetime | None:
        dates = []
        own = _timestamp(saved.get(source.key, {}).get("next_allowed_at"))
        if own:
            dates.append(own)
        # A throttled provider gets a shared cooling-off period. Otherwise
        # checking a different employer immediately could repeat the block.
        for status in saved.values():
            if status.get("provider") == source.provider and status.get("status") == "blocked" and status.get("provider_throttled"):
                value = _timestamp(status.get("next_allowed_at"))
                if value:
                    dates.append(value)
        return max(dates, default=None)

    @classmethod
    def _due(cls, source: SourceSpec, saved: dict[str, dict], preferences: SearchPreferences, now: datetime) -> datetime:
        previous = _timestamp(saved.get(source.key, {}).get("last_checked_at"))
        scheduled = previous + timedelta(minutes=preferences.search_interval_minutes) if previous else now
        allowed = cls._next_allowed(source, saved)
        return max(scheduled, allowed) if allowed else scheduled

    def snapshot(self) -> dict:
        preferences = self.workspace.preferences()
        saved = self.workspace.source_status()
        configured = configured_sources(preferences)
        now = utc_now()
        sources = []
        for source in configured:
            status = saved.get(source.key, {"provider": source.provider, "board": source.board, "status": "pending",
                                            "message": "Waiting for the first search.", "checked": 0, "new": 0,
                                            "already_saved": 0, "filtered": 0, "invalid": 0, "resolved": True})
            allowed = self._next_allowed(source, saved)
            status = dict(status, url=source.url, key=source.key,
                          next_due_at=self._due(source, saved, preferences, now).isoformat())
            if allowed and allowed > now:
                status["retry_at"] = allowed.isoformat()
            sources.append(status)
        with self._lock:
            running, pending, active, generation = self._running, self._pending, self._active, self._generation
            total, processed = self._total, self._processed
        last = max((item["last_checked_at"] for item in sources if item.get("last_checked_at")), default=None)
        due = min((item["next_due_at"] for item in sources), default=None) if preferences.monitoring_enabled else None
        return {"monitoring_enabled": preferences.monitoring_enabled, "running": running or pending,
                "active_source": active, "generation": generation, "last_check": last, "next_check": due,
                "total": total, "processed": processed, "sources": sources,
                "problem_count": sum(item["status"] in _PROBLEM_STATES and not item.get("resolved") for item in sources)}

    def _loop(self):
        while not self._stop.is_set():
            self._wake.clear()
            with self._lock:
                manual = self._pending
            try:
                preferences = self.workspace.preferences()
                sources = configured_sources(preferences)
                if manual:
                    self.run_once(sources, requested=True)
                elif preferences.monitoring_enabled:
                    now = utc_now()
                    saved = self.workspace.source_status()
                    due = [source for source in sources if self._due(source, saved, preferences, now) <= now]
                    if due:
                        self.run_once(due, automatic=True)
            except RevisionConflict:
                # The backwards-compatible direct search may already be running.
                pass
            except (WorkspaceError, OSError, sqlite3.Error):
                # A workspace may be temporarily unavailable while the local
                # process is starting or another operation is committing data.
                _LOGGER.warning("The local workspace was temporarily unavailable during a board search.")
            except Exception:
                _LOGGER.exception("The local board monitor could not complete a cycle.")
            self._wake.wait(10)

    def _outcome(self, source: SourceSpec, result: SourceResult, *, new: int, existing: int, filtered: int,
                 invalid: int, verified: int, awaiting: int, previous: dict, filter_reasons: dict | None = None) -> dict:
        now = utc_now()
        failures = previous.get("failures", 0) + 1 if result.status in {"blocked", "error", "unavailable"} else 0
        delay = 30 if result.status in {"checked", "partial"} else 0
        if result.status == "blocked":
            delay = max(900, min(21600, 900 * 2 ** min(failures - 1, 5)), result.retry_after_seconds or 0)
        elif result.status == "unavailable":
            delay = 6 * 3600
        elif result.status == "error":
            delay = min(3600, 120 * 2 ** min(failures - 1, 5))
        next_allowed = now + timedelta(seconds=min(delay, 365 * 86400)) if delay else None
        return {"provider": source.provider, "board": source.board, "status": result.status,
                "message": result.message, "checked": result.checked, "new": new, "already_saved": existing,
                "filtered": filtered, "invalid": invalid, "verified_dates": verified, "dates_pending": awaiting,
                "filter_reasons": filter_reasons or {}, "provider_throttled": result.provider_throttled,
                "last_checked_at": now.isoformat(), "next_allowed_at": next_allowed.isoformat() if next_allowed else None,
                "failures": failures,
                "resolved": result.status not in _PROBLEM_STATES or (result.status == "partial" and bool(result.next_cursor) and not invalid),
                "cursor": result.next_cursor}

    def _run_source(self, source: SourceSpec, client, profile: ApplicantProfile, preferences: SearchPreferences,
                    previous: dict) -> dict:
        provider = self._provider_factory(client, source.provider)
        result = provider.search(source.board, cancelled=self._cancel.is_set, cursor=int(previous.get("cursor") or 0))
        new = existing = verified = 0
        filtered, invalid = result.filtered, result.invalid
        filter_reasons = {"provider": result.filtered} if result.filtered else {}
        date_candidates: list[tuple[int, datetime, JobPosting]] = []
        for posting in result.jobs:
            if self._stop.is_set() or self._cancel.is_set():
                break
            try:
                known = self.workspace.find_job(posting)
                keep, fit, reason = _candidate_fit(self.workspace, posting, profile, preferences)
                if known is None and not keep:
                    filtered += 1
                    filter_reasons[reason] = filter_reasons.get(reason, 0) + 1
                    continue
                job_id, created = self.workspace.put_job(posting)
                new += int(created)
                existing += int(not created)
                if source.provider == "greenhouse" and keep and not posting.posted_at and not self._cancel.is_set():
                    record = self.workspace.job(job_id)
                    saved = self.workspace.posting(job_id)
                    last_check = saved.date_checked_at
                    if record["state"] == "opportunity" and not saved.posted_at and (last_check is None or utc_now() - last_check >= timedelta(days=14)):
                        date_candidates.append((fit.score if fit and fit.score is not None else -1,
                                                posting.updated_at or posting.first_seen_at, saved))
            except WorkspaceError:
                invalid += 1
                result.incomplete()
        # Verify newer/high-fit Greenhouse candidates first, with a fixed
        # budget. Subsequent scans move on to the remaining unknown records.
        if isinstance(provider, GreenhouseProvider) and result.status not in {"blocked", "cancelled"}:
            date_candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
            for _, _, posting in date_candidates[:_DATE_CHECK_LIMIT]:
                if self._cancel.is_set() or self._stop.is_set():
                    break
                try:
                    checked = provider.verify_date(posting)
                    self.workspace.put_job(checked)
                    verified += int(checked.posted_at is not None)
                except BoardReadError as exc:
                    if exc.status == "blocked":
                        result.status, result.message = exc.status, "Postings were saved. Publication date checks were limited by the provider."
                        result.retry_after_seconds = exc.retry_after
                        result.provider_throttled = exc.provider_throttled
                        break
                    if exc.status == "unavailable":
                        attempted = posting.model_dump()
                        attempted["date_checked_at"] = utc_now()
                        self.workspace.put_job(JobPosting.model_validate(attempted))
                        continue
                    result.incomplete()
                    break
                except (ValueError, WorkspaceError):
                    result.incomplete()
        if self._cancel.is_set() and result.status == "checked":
            result.status, result.message = "cancelled", "Search paused. Available postings were kept."
        if self._cancel.is_set() or self._stop.is_set():
            result.next_cursor = int(previous.get("cursor") or 0)
        return self._outcome(source, result, new=new, existing=existing, filtered=filtered, invalid=invalid,
                             verified=verified, awaiting=max(0, len(date_candidates) - verified), previous=previous,
                             filter_reasons=filter_reasons)

    def run_once(self, sources: list[SourceSpec], *, automatic: bool = False, requested: bool = False) -> list[dict]:
        if not sources:
            if requested:
                with self._lock:
                    self._pending = False
            return []
        if not self._run_lock.acquire(blocking=False):
            raise RevisionConflict("A board search is already running.")
        with self._lock:
            if requested and not self._pending:
                self._run_lock.release()
                return []
            if requested:
                self._pending = False
            self._cancel.clear()
            self._running, self._automatic, self._total, self._processed = True, automatic, len(sources), 0
        results = []
        try:
            profile, _ = self.workspace.profile()
            preferences = self.workspace.preferences()
            saved = self.workspace.source_status()
            with self._client_factory() as client:
                for source in sources:
                    if self._stop.is_set() or self._cancel.is_set():
                        break
                    allowed = self._next_allowed(source, saved)
                    if allowed and allowed > utc_now():
                        previous = saved.get(source.key, {})
                        results.append(dict(previous, provider=source.provider, board=source.board, status="waiting",
                                            message="Provider retry delay is active.", checked=0, new=0, already_saved=0,
                                            filtered=0, invalid=0, retry_at=allowed.isoformat()))
                        with self._lock:
                            self._processed += 1
                        continue
                    with self._lock:
                        self._active = source.key
                    try:
                        outcome = self._run_source(source, client, profile, preferences, saved.get(source.key, {}))
                    except Exception:
                        # A failed connector must not prevent the other public
                        # boards from being checked. Details remain local.
                        _LOGGER.exception("Job board search failed for %s", source.key)
                        failure = SourceResult(source.board, "error", "The board could not finish checking postings. Try again later.", provider=source.provider)
                        outcome = self._outcome(source, failure, new=0, existing=0, filtered=0, invalid=0,
                                                verified=0, awaiting=0, previous=saved.get(source.key, {}))
                    if self._stop.is_set():
                        break
                    self.workspace.save_source_status(source.key, outcome)
                    saved[source.key] = outcome
                    results.append(outcome)
                    with self._lock:
                        self._processed += 1
                        self._generation += 1
        finally:
            with self._lock:
                self._running = False
                self._active = None
                self._generation += 1
            self._run_lock.release()
        if self.on_complete and any(result.get("checked", 0) for result in results) and not self._stop.is_set():
            self.on_complete()
        return results
