"""Read-only connectors to published employer job boards."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from html.parser import HTMLParser
import json
import re
from typing import Literal, Protocol

import httpx

from .identity import greenhouse_opening, provider_identity, uuid_opening
from .postings import JobPosting, public_posting_url, utc_now
from .profile import SearchPreferences


_BOARD = re.compile(r"^[A-Za-z0-9_-]{1,100}$")
_GREENHOUSE = "https://boards-api.greenhouse.io/v1/boards/"
_LEVER = "https://api.lever.co/v0/postings/"
_LEVER_EU = "https://api.eu.lever.co/v0/postings/"
_ASHBY = "https://api.ashbyhq.com/posting-api/job-board/"
_MAX_BYTES = 20 * 1024 * 1024
_MAX_JOBS = 2000
_LEVER_PAGE = 100
_LEVER_BUDGET = 500
ProviderName = Literal["greenhouse", "lever", "lever-eu", "ashby"]


@dataclass(frozen=True)
class SourceSpec:
    provider: ProviderName
    board: str

    def __post_init__(self):
        if self.provider not in {"greenhouse", "lever", "lever-eu", "ashby"} or not _BOARD.fullmatch(self.board):
            raise ValueError("Enter a valid public job board name.")

    @property
    def key(self) -> str:
        return f"{self.provider}:{self.board.casefold()}"

    @property
    def url(self) -> str:
        host = {"greenhouse": "job-boards.greenhouse.io", "lever": "jobs.lever.co",
                "lever-eu": "jobs.eu.lever.co", "ashby": "jobs.ashbyhq.com"}[self.provider]
        return f"https://{host}/{self.board}"


def configured_sources(preferences: SearchPreferences) -> list[SourceSpec]:
    return [SourceSpec(provider, board) for provider, boards in (
        ("greenhouse", preferences.greenhouse_boards), ("lever", preferences.lever_boards),
        ("lever-eu", preferences.lever_eu_boards), ("ashby", preferences.ashby_boards),
    ) for board in boards]


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden += 1
        elif tag in {"br", "p", "div", "li", "h1", "h2", "h3", "h4"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style"} and self.hidden:
            self.hidden -= 1
        elif tag in {"p", "div", "li", "h1", "h2", "h3", "h4"}:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def description_text(value: str) -> str:
    parser = _Text()
    parser.feed(unescape(value[:200000]))
    return "\n".join(line.strip() for line in "".join(parser.parts).splitlines() if line.strip())[:40000]


def _date(value) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _retry_after(value: str | None) -> int | None:
    if not value:
        return None
    try:
        if value.isdigit():
            return max(0, int(value))
        parsed = parsedate_to_datetime(value)
        return max(0, round((parsed.astimezone(timezone.utc) - utc_now()).total_seconds()))
    except (TypeError, ValueError, OverflowError):
        return None


@dataclass
class SourceResult:
    board: str
    status: str
    message: str
    jobs: list[JobPosting] = field(default_factory=list)
    checked: int = 0
    invalid: int = 0
    provider: ProviderName = "greenhouse"
    filtered: int = 0
    retry_after_seconds: int | None = None
    provider_throttled: bool = False
    next_cursor: int = 0

    def incomplete(self):
        if self.status == "checked":
            self.status = "partial"
            self.message = "Available postings were kept. Some records were incomplete or outside this scan's limits."


class SourceProvider(Protocol):
    def search(self, board: str, *, cancelled: Callable[[], bool] = ..., cursor: int = 0) -> SourceResult: ...


class BoardReadError(Exception):
    def __init__(self, status: str, message: str, retry_after: int | None = None, *, provider_throttled: bool = False):
        self.status, self.message, self.retry_after = status, message, retry_after
        self.provider_throttled = provider_throttled
        super().__init__(message)


def _fetch_json(client: httpx.Client, url: str, *, params: dict | None = None):
    try:
        with client.stream("GET", url, params=params) as response:
            if response.status_code in {401, 403, 429}:
                retry = _retry_after(response.headers.get("Retry-After"))
                raise BoardReadError("blocked", "The job board limited or denied this request.", retry,
                                     provider_throttled=response.status_code == 429 or retry is not None)
            if response.status_code == 404:
                raise BoardReadError("unavailable", "This public job board could not be found.")
            response.raise_for_status()
            data = bytearray()
            for chunk in response.iter_bytes():
                if len(data) + len(chunk) > _MAX_BYTES:
                    raise BoardReadError("partial", "The board response exceeded the request size limit.")
                data.extend(chunk)
            return json.loads(data)
    except (httpx.HTTPError, TypeError, ValueError, UnicodeError) as exc:
        raise BoardReadError("error", "The job board could not be read. Try again later.") from exc


def _failure(result: SourceResult, error: BoardReadError):
    result.status = error.status
    result.message = ("Available postings were kept. " if result.jobs else "") + error.message
    result.retry_after_seconds = error.retry_after
    result.provider_throttled = error.provider_throttled


def _rows(data, key: str | None = None) -> list:
    if key is not None:
        data = data.get(key) if isinstance(data, dict) else None
    if not isinstance(data, list):
        raise BoardReadError("error", "The public board returned an unexpected response.")
    return data


def _workplace(value) -> str:
    return {"remote": "remote", "hybrid": "hybrid", "onsite": "on-site", "on-site": "on-site"}.get(str(value).casefold(), "unspecified")


def _locations(*values) -> str:
    return " · ".join(dict.fromkeys(value.strip() for value in values if isinstance(value, str) and value.strip()))[:300]


def _country_values(*values) -> list[str]:
    return list(dict.fromkeys(value.strip()[:100] for value in values if isinstance(value, str) and value.strip()))[:10]


def _source_links(url: str, apply_url, opening: str) -> list[str]:
    if not isinstance(apply_url, str) or provider_identity({"url": apply_url}) != opening:
        return [url]
    try:
        return [url, public_posting_url(apply_url)]
    except ValueError:
        return [url]


class GreenhouseProvider:
    def __init__(self, client: httpx.Client):
        self.client = client

    def search(self, board: str, *, cancelled=lambda: False, cursor: int = 0) -> SourceResult:
        board = SourceSpec("greenhouse", board.strip()).board
        result = SourceResult(board, "checked", "Search completed.")
        try:
            rows = _rows(_fetch_json(self.client, _GREENHOUSE + board + "/jobs", params={"content": "true"}), "jobs")
        except BoardReadError as exc:
            _failure(result, exc)
            return result

        company = ""
        if not cancelled() and any(isinstance(row, dict) and not row.get("company_name") for row in rows[:_MAX_JOBS]):
            try:
                metadata = _fetch_json(self.client, _GREENHOUSE + board)
                if isinstance(metadata, dict):
                    company = str(metadata.get("name") or "").strip()[:250]
            except BoardReadError as exc:
                if exc.status == "blocked":
                    _failure(result, exc)
        for row in rows[:_MAX_JOBS]:
            if cancelled():
                result.status, result.message = "cancelled", "Search paused before this board finished."
                break
            result.checked += 1
            if not isinstance(row, dict):
                result.invalid += 1
                continue
            identifier = str(row.get("id") or "")
            expected = greenhouse_opening(board, identifier)
            if not expected:
                result.invalid += 1
                continue
            reported_company = str(row.get("company_name") or company).strip()[:250]
            location = row.get("location")
            location = location.get("name", "") if isinstance(location, dict) else str(location or "")
            try:
                job = JobPosting(
                    url=str(row.get("absolute_url") or ""), company=reported_company or board,
                    company_name_verified=bool(reported_company), title=str(row.get("title") or "")[:250],
                    location=str(location)[:300], description=description_text(str(row.get("content") or "")),
                    source="greenhouse", ats_board=board.lower(), public_job_id=identifier,
                    posted_at=_date(row.get("first_published") or row.get("first_published_at")),
                    date_source="first_published", updated_at=_date(row.get("updated_at")),
                )
                if job.provider_id != expected:
                    raise ValueError("Different provider posting identity")
            except (TypeError, ValueError):
                result.invalid += 1
                continue
            result.jobs.append(job)
        if len(rows) > _MAX_JOBS or result.invalid:
            result.incomplete()
        return result

    def verify_date(self, job: JobPosting) -> JobPosting:
        # The list endpoint may omit first_published. Read the exact public
        # job when selected for verification; updated_at is never substituted.
        board = SourceSpec("greenhouse", job.ats_board).board
        expected = greenhouse_opening(board, job.public_job_id)
        if expected is None or expected != job.provider_id:
            raise ValueError("Invalid Greenhouse posting identity")
        data = _fetch_json(self.client, _GREENHOUSE + board + "/jobs/" + job.public_job_id)
        if not isinstance(data, dict) or str(data.get("id") or "") != job.public_job_id:
            raise BoardReadError("error", "The exact posting date could not be verified.")
        date = _date(data.get("first_published"))
        details = job.model_dump()
        details.update(posted_at=date, date_source="first_published" if date else "unknown", date_checked_at=utc_now())
        reported_company = str(data.get("company_name") or "").strip()[:250]
        if reported_company:
            details.update(company=reported_company, company_name_verified=True)
        return JobPosting.model_validate(details)


class LeverProvider:
    def __init__(self, client: httpx.Client, *, eu: bool = False):
        self.client = client
        self.provider = "lever-eu" if eu else "lever"
        self.base = _LEVER_EU if eu else _LEVER

    def _posting(self, row: dict, board: str) -> JobPosting:
        identifier = str(row.get("id") or "")
        expected = uuid_opening("lever", board, identifier)
        url = str(row.get("hostedUrl") or "")
        if not expected or provider_identity({"url": url}) != expected:
            raise ValueError("Invalid Lever posting identity")
        categories = row.get("categories") or {}
        if not isinstance(categories, dict):
            categories = {}
        alternatives = categories.get("allLocations")
        location = _locations(categories.get("location"), *(alternatives if isinstance(alternatives, list) else []))
        description = [str(row.get("descriptionPlain") or description_text(str(row.get("description") or "")))]
        for group in row.get("lists") or []:
            if isinstance(group, dict):
                heading = str(group.get("text") or "").strip().rstrip(":")
                content = description_text(str(group.get("content") or ""))
                description.append("\n".join(part for part in (heading + ":" if heading else "", content) if part))
        description.append(str(row.get("additionalPlain") or description_text(str(row.get("additional") or ""))))
        return JobPosting(url=url, source_urls=_source_links(url, row.get("applyUrl"), expected),
                          company=board, company_name_verified=False, title=str(row.get("text") or "")[:250],
                          location=location, location_countries=_country_values(row.get("country")),
                          workplace_type=_workplace(row.get("workplaceType")), description="\n".join(filter(None, description))[:40000],
                          source=self.provider, ats_board=board.lower(), public_job_id=identifier)

    def search(self, board: str, *, cancelled=lambda: False, cursor: int = 0) -> SourceResult:
        board = SourceSpec(self.provider, board.strip()).board
        result = SourceResult(board, "checked", "Search completed.", provider=self.provider)
        seen = set()
        for offset in range(max(0, cursor), max(0, cursor) + _LEVER_BUDGET, _LEVER_PAGE):
            if cancelled():
                result.status, result.message = "cancelled", "Search paused before this board finished."
                result.next_cursor = offset
                return result
            try:
                rows = _rows(_fetch_json(self.client, self.base + board,
                                         params={"mode": "json", "skip": offset, "limit": _LEVER_PAGE}))
            except BoardReadError as exc:
                _failure(result, exc)
                result.next_cursor = offset
                return result
            for row in rows[:_LEVER_PAGE]:
                result.checked += 1
                try:
                    if not isinstance(row, dict):
                        raise ValueError("Invalid Lever record")
                    job = self._posting(row, board)
                except (TypeError, ValueError):
                    result.invalid += 1
                    continue
                if job.provider_id in seen:
                    result.filtered += 1
                    continue
                seen.add(job.provider_id)
                result.jobs.append(job)
            if len(rows) < _LEVER_PAGE:
                if result.invalid:
                    result.incomplete()
                return result
        result.next_cursor = max(0, cursor) + _LEVER_BUDGET
        result.incomplete()
        if result.status == "partial":
            result.message = "More postings remain. The next search will continue through this board."
        return result


class AshbyProvider:
    def __init__(self, client: httpx.Client):
        self.client = client

    def _posting(self, row: dict, board: str) -> JobPosting:
        url = str(row.get("jobUrl") or "")
        opening = provider_identity({"url": url})
        if not opening or not opening.startswith(f"ashby:{board.lower()}:"):
            raise ValueError("Invalid Ashby posting identity")
        identifier = opening.rsplit(":", 1)[-1]
        supplied = row.get("id")
        if supplied and uuid_opening("ashby", board, str(supplied)) != opening:
            raise ValueError("Different Ashby posting identity")
        address = row.get("address") or {}
        postal = (address.get("postalAddress") or {}) if isinstance(address, dict) else {}
        countries = [postal.get("addressCountry")] if isinstance(postal, dict) else []
        locations = [row.get("location")]
        for alternative in row.get("secondaryLocations") or []:
            if not isinstance(alternative, dict):
                continue
            locations.append(alternative.get("location"))
            address = alternative.get("address") or {}
            if isinstance(address, dict):
                countries.append(address.get("addressCountry"))
        return JobPosting(url=url, source_urls=_source_links(url, row.get("applyUrl"), opening),
                          company=board, company_name_verified=False, title=str(row.get("title") or "")[:250],
                          location=_locations(*locations), location_countries=_country_values(*countries),
                          workplace_type=_workplace(row.get("workplaceType")),
                          description=str(row.get("descriptionPlain") or description_text(str(row.get("descriptionHtml") or "")))[:40000],
                          source="ashby", ats_board=board.lower(), public_job_id=identifier,
                          posted_at=_date(row.get("publishedAt")), date_source="last_published")

    def search(self, board: str, *, cancelled=lambda: False, cursor: int = 0) -> SourceResult:
        board = SourceSpec("ashby", board.strip()).board
        result = SourceResult(board, "checked", "Search completed.", provider="ashby")
        try:
            rows = _rows(_fetch_json(self.client, _ASHBY + board, params={"includeCompensation": "false"}), "jobs")
        except BoardReadError as exc:
            _failure(result, exc)
            return result
        for row in rows[:_MAX_JOBS]:
            if cancelled():
                result.status, result.message = "cancelled", "Search paused before this board finished."
                break
            result.checked += 1
            if not isinstance(row, dict):
                result.invalid += 1
                continue
            if row.get("isListed") is False:
                result.filtered += 1
                continue
            try:
                result.jobs.append(self._posting(row, board))
            except (TypeError, ValueError):
                result.invalid += 1
        if len(rows) > _MAX_JOBS or result.invalid:
            result.incomplete()
        return result


def provider_for(client: httpx.Client, name: ProviderName) -> SourceProvider:
    if name == "greenhouse":
        return GreenhouseProvider(client)
    if name == "ashby":
        return AshbyProvider(client)
    return LeverProvider(client, eu=name == "lever-eu")
