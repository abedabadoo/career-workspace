"""Local persistence, optimistic profile revisions and portable record backups."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import timedelta
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
from uuid import uuid4

from .fit import FitAssessment, assess_fit, priority_key
from .document_versions import DocumentVersion
from .identity import provider_identity
from .postings import JobPosting, canonical_url, utc_now
from .profile import ApplicantProfile, SearchPreferences


EDITION = "career-workspace-public"
SCHEMA = 3
MARKER = ".career-workspace.json"
_MAX_BACKUP = 20 * 1024 * 1024


class WorkspaceError(ValueError):
    pass


class RevisionConflict(WorkspaceError):
    pass


def default_data_dir() -> Path:
    if sys.platform == "win32":
        root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        root = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return root / "CareerWorkspacePublic"


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _atomic_text(path: Path, value: str) -> None:
    fd, temporary = tempfile.mkstemp(prefix=".staged-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class Workspace:
    def __init__(self, root: Path):
        self.root = Path(root).expanduser().resolve()
        self._claim_directory()
        self.database = self.root / "workspace.sqlite3"
        if self.database.is_symlink():
            raise WorkspaceError("The workspace database must be a local file.")
        self._initialize()

    def _claim_directory(self) -> None:
        if not self.root.exists():
            self.root.mkdir(parents=True, mode=0o700)
        if not self.root.is_dir():
            raise WorkspaceError("Choose an empty folder for this application.")
        marker = self.root / MARKER
        if marker.is_file() and not marker.is_symlink():
            try:
                identity = json.loads(marker.read_text(encoding="utf-8"))
            except (ValueError, OSError) as exc:
                raise WorkspaceError("The workspace identity could not be read.") from exc
            if not isinstance(identity, dict) or identity.get("edition") != EDITION:
                raise WorkspaceError("This workspace belongs to a different application.")
            return
        if any(self.root.iterdir()):
            raise WorkspaceError("Choose a new empty folder or an existing workspace created by this application.")
        _atomic_text(marker, _json({"edition": EDITION, "schema": SCHEMA}))

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.database, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=10000")
        try:
            yield db
        finally:
            db.close()

    def _initialize(self):
        with self.connection() as db, db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA:
                raise WorkspaceError("This workspace needs a newer version of the application.")
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS profile (
                    id INTEGER PRIMARY KEY CHECK(id=1),
                    revision INTEGER NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY, value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    canonical TEXT NOT NULL UNIQUE,
                    provider_id TEXT UNIQUE,
                    payload TEXT NOT NULL,
                    state TEXT NOT NULL CHECK(state IN ('opportunity','applied','removed')),
                    applied_at TEXT
                );
                CREATE TABLE IF NOT EXISTS documents (
                    id TEXT PRIMARY KEY,
                    job_id TEXT REFERENCES jobs(id),
                    profile_revision INTEGER NOT NULL,
                    relative_path TEXT NOT NULL UNIQUE,
                    sha256 TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    checks TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS job_links (
                    canonical TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL REFERENCES jobs(id)
                );
                CREATE TABLE IF NOT EXISTS source_status (
                    source_key TEXT PRIMARY KEY,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS application_events (
                    id INTEGER PRIMARY KEY,
                    job_id TEXT NOT NULL REFERENCES jobs(id),
                    state TEXT NOT NULL CHECK(state IN ('opportunity','applied','removed')),
                    occurred_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS resume_drafts (
                    id TEXT PRIMARY KEY,
                    job_id TEXT REFERENCES jobs(id),
                    profile_revision INTEGER NOT NULL,
                    input_key TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    payload TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS draft_inputs ON resume_drafts(input_key, updated_at);
                CREATE INDEX IF NOT EXISTS draft_jobs ON resume_drafts(job_id, updated_at);
                CREATE TABLE IF NOT EXISTS document_exports (
                    document_id TEXT NOT NULL REFERENCES documents(id),
                    path TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    exported_at TEXT NOT NULL,
                    PRIMARY KEY(document_id,path)
                );
            """)
            if version < 2:
                # Legacy rows already have unique canonical URLs. Backfill
                # exact identities without changing application/document IDs.
                db.execute("INSERT OR IGNORE INTO job_links SELECT canonical,id FROM jobs")
                db.execute("INSERT INTO application_events(job_id,state,occurred_at) SELECT id,state,applied_at "
                           "FROM jobs WHERE state='applied' AND applied_at IS NOT NULL")
            db.execute("INSERT OR IGNORE INTO profile VALUES (1,0,?)",
                       (_json(ApplicantProfile().model_dump(mode="json")),))
            db.execute("INSERT OR IGNORE INTO settings VALUES ('preferences',?)",
                       (_json(SearchPreferences().model_dump(mode="json")),))
            db.execute("INSERT OR IGNORE INTO settings VALUES ('onboarding','0')")
            db.execute(f"PRAGMA user_version={SCHEMA}")
        if version < SCHEMA:
            _atomic_text(self.root / MARKER, _json({"edition": EDITION, "schema": SCHEMA}))

    def profile(self) -> tuple[ApplicantProfile, int]:
        with self.connection() as db:
            row = db.execute("SELECT revision,payload FROM profile WHERE id=1").fetchone()
            return ApplicantProfile.model_validate_json(row["payload"]), row["revision"]

    def save_profile(self, profile: ApplicantProfile, *, expected_revision: int) -> int:
        profile = ApplicantProfile.model_validate(profile)
        with self.connection() as db, db:
            changed = db.execute("UPDATE profile SET revision=revision+1,payload=? WHERE id=1 AND revision=?",
                                 (_json(profile.model_dump(mode="json")), expected_revision)).rowcount
            if changed != 1:
                raise RevisionConflict("Your profile changed. Review the saved version before replacing it.")
        return expected_revision + 1

    def preferences(self) -> SearchPreferences:
        with self.connection() as db:
            row = db.execute("SELECT value FROM settings WHERE key='preferences'").fetchone()
        return SearchPreferences.model_validate_json(row["value"])

    def save_preferences(self, preferences: SearchPreferences) -> None:
        preferences = SearchPreferences.model_validate(preferences)
        with self.connection() as db, db:
            db.execute("UPDATE settings SET value=? WHERE key='preferences'",
                       (_json(preferences.model_dump(mode="json")),))

    def setting(self, key: str, default):
        with self.connection() as db:
            row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def save_setting(self, key: str, value) -> None:
        with self.connection() as db, db:
            db.execute("INSERT INTO settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                       (key, _json(value)))

    def onboarding_step(self) -> int:
        with self.connection() as db:
            return int(db.execute("SELECT value FROM settings WHERE key='onboarding'").fetchone()["value"])

    def set_onboarding_step(self, step: int) -> None:
        if not 0 <= step <= 4:
            raise WorkspaceError("Invalid onboarding step.")
        with self.connection() as db, db:
            db.execute("UPDATE settings SET value=? WHERE key='onboarding'", (str(step),))

    @staticmethod
    def _record(row) -> dict:
        payload = json.loads(row["payload"])
        return {"id": row["id"], **payload, "state": row["state"], "applied_at": row["applied_at"]}

    def jobs(self, *, include_removed: bool = False) -> list[dict]:
        statement = "SELECT * FROM jobs" + ("" if include_removed else " WHERE state!='removed'")
        with self.connection() as db:
            return [self._record(row) for row in db.execute(statement + " ORDER BY rowid DESC")]

    def job(self, job_id: str) -> dict:
        with self.connection() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise WorkspaceError("This posting could not be found.")
        return self._record(row)

    def posting(self, job_id: str) -> JobPosting:
        return self._posting_record(self.job(job_id))

    @staticmethod
    def _link_keys(posting: JobPosting) -> list[str]:
        keys = []
        for url in posting.source_urls:
            other = provider_identity({"url": url})
            if other and posting.provider_id and other != posting.provider_id:
                raise WorkspaceError("The posting contains conflicting employer job links.")
            keys.append(canonical_url(url))
        return list(dict.fromkeys([posting.canonical, *keys]))

    @classmethod
    def _matching_jobs(cls, db, posting: JobPosting):
        keys = cls._link_keys(posting)
        slots = ",".join("?" for _ in keys)
        rows = db.execute(
            f"SELECT * FROM jobs WHERE (provider_id IS NOT NULL AND provider_id=?) "
            f"OR canonical IN ({slots}) OR id IN (SELECT job_id FROM job_links WHERE canonical IN ({slots}))",
            (posting.provider_id, *keys, *keys),
        ).fetchall()
        if len(rows) > 1:
            raise WorkspaceError("Two existing records have conflicting posting identities.")
        if rows and rows[0]["provider_id"] and posting.provider_id and rows[0]["provider_id"] != posting.provider_id:
            raise WorkspaceError("Two distinct employer requisitions share a conflicting link.")
        return rows

    def find_job(self, posting: JobPosting) -> str | None:
        with self.connection() as db:
            rows = self._matching_jobs(db, posting)
        return rows[0]["id"] if rows else None

    @classmethod
    def _put_job(cls, db, posting: JobPosting, preferred_id: str | None = None) -> tuple[str, bool]:
        rows = cls._matching_jobs(db, posting)
        if rows:
            old = rows[0]
            previous = JobPosting.model_validate_json(old["payload"])
            # An incomplete later source cannot discard a verified description,
            # employer, original discovery time or an explicit posting date.
            changes = posting.model_dump()
            changes["first_seen_at"] = min(previous.first_seen_at, posting.first_seen_at)
            if (posting.posted_at is None or (previous.posted_at is not None and
                    (previous.date_source == "first_published" or posting.date_source != "first_published" and previous.date_source == "provider_reported"))):
                changes["posted_at"] = previous.posted_at
                changes["date_source"] = previous.date_source
            if posting.date_source == previous.date_source == "first_published" and previous.posted_at and posting.posted_at:
                changes["posted_at"] = min(previous.posted_at, posting.posted_at)
            changes["updated_at"] = posting.updated_at or previous.updated_at
            changes["date_checked_at"] = max((value for value in (posting.date_checked_at, previous.date_checked_at) if value), default=None)
            changes["description"] = posting.description or previous.description
            changes["source_urls"] = list(dict.fromkeys([previous.url, *previous.source_urls, posting.url, *posting.source_urls]))[:20]
            changes["location_countries"] = posting.location_countries or previous.location_countries
            if posting.workplace_type == "unspecified":
                changes["workplace_type"] = previous.workplace_type
            if previous.source != "manual" and posting.source == "manual":
                changes["source"] = previous.source
                changes["ats_board"] = previous.ats_board
                changes["public_job_id"] = previous.public_job_id
                changes["url"] = previous.url
                changes["title"] = previous.title
                if previous.company_name_verified or not posting.company_name_verified:
                    changes["company"] = previous.company
                    changes["company_name_verified"] = previous.company_name_verified
                changes["location"] = previous.location or posting.location
            elif previous.company_name_verified and not posting.company_name_verified:
                changes["company"] = previous.company
                changes["company_name_verified"] = True
            merged = JobPosting.model_validate(changes)
            db.execute("UPDATE jobs SET canonical=?,provider_id=?,payload=? WHERE id=?",
                       (merged.canonical, merged.provider_id, _json(merged.model_dump(mode="json")), old["id"]))
            db.executemany("INSERT OR IGNORE INTO job_links VALUES (?,?)",
                           ((key, old["id"]) for key in cls._link_keys(merged)))
            return old["id"], False
        job_id = preferred_id or uuid4().hex
        if db.execute("SELECT 1 FROM jobs WHERE id=?", (job_id,)).fetchone():
            job_id = uuid4().hex
        db.execute("INSERT INTO jobs VALUES (?,?,?,?,?,NULL)",
                   (job_id, posting.canonical, posting.provider_id, _json(posting.model_dump(mode="json")), "opportunity"))
        db.executemany("INSERT INTO job_links VALUES (?,?)", ((key, job_id) for key in cls._link_keys(posting)))
        return job_id, True

    def put_job(self, posting: JobPosting) -> tuple[str, bool]:
        with self.connection() as db, db:
            db.execute("BEGIN IMMEDIATE")
            return self._put_job(db, JobPosting.model_validate(posting))

    def set_job_state(self, job_id: str, state: str) -> None:
        if state not in {"opportunity", "applied", "removed"}:
            raise WorkspaceError("Invalid posting state.")
        with self.connection() as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT state FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None:
                raise WorkspaceError("This posting could not be found.")
            if row["state"] != state:
                timestamp = utc_now().isoformat()
                db.execute("UPDATE jobs SET state=?,applied_at=? WHERE id=?",
                           (state, timestamp if state == "applied" else None, job_id))
                db.execute("INSERT INTO application_events(job_id,state,occurred_at) VALUES (?,?,?)",
                           (job_id, state, timestamp))

    def remove_old_jobs(self, days: int = 7) -> int:
        if not 1 <= days <= 365:
            raise WorkspaceError("Choose a posting age between one and 365 days.")
        now = utc_now()
        cutoff = now - timedelta(days=days)
        with self.connection() as db, db:
            db.execute("BEGIN IMMEDIATE")
            expired = []
            for row in db.execute("SELECT id,payload FROM jobs WHERE state='opportunity'"):
                posting = JobPosting.model_validate_json(row["payload"])
                if posting.posted_at and posting.posted_at <= cutoff and posting.date_source != "unknown":
                    expired.append(row["id"])
            db.executemany("UPDATE jobs SET state='removed' WHERE id=?", ((job_id,) for job_id in expired))
            db.executemany("INSERT INTO application_events(job_id,state,occurred_at) VALUES (?,'removed',?)",
                           ((job_id, now.isoformat()) for job_id in expired))
        return len(expired)

    def source_status(self) -> dict[str, dict]:
        with self.connection() as db:
            return {row["source_key"]: json.loads(row["payload"]) for row in db.execute("SELECT * FROM source_status")}

    def save_source_status(self, key: str, payload: dict) -> None:
        with self.connection() as db, db:
            db.execute("INSERT INTO source_status VALUES (?,?) ON CONFLICT(source_key) DO UPDATE SET payload=excluded.payload",
                       (key, _json(payload)))

    def resolve_source_problems(self) -> int:
        with self.connection() as db, db:
            db.execute("BEGIN IMMEDIATE")
            changed = 0
            for row in db.execute("SELECT * FROM source_status").fetchall():
                payload = json.loads(row["payload"])
                if payload.get("status") in {"blocked", "error", "partial", "unavailable"} and not payload.get("resolved"):
                    payload["resolved"] = True
                    db.execute("UPDATE source_status SET payload=? WHERE source_key=?", (_json(payload), row["source_key"]))
                    changed += 1
            return changed

    @staticmethod
    def _posting_record(record: dict) -> JobPosting:
        return JobPosting.model_validate({key: value for key, value in record.items() if key not in {"id", "state", "applied_at", "fit"}})

    @staticmethod
    @lru_cache(maxsize=2048)
    def _cached_fit(profile_json: str, preferences_json: str, posting_json: str, month: str) -> FitAssessment:
        return assess_fit(ApplicantProfile.model_validate_json(profile_json), JobPosting.model_validate_json(posting_json),
                          SearchPreferences.model_validate_json(preferences_json))

    def assess_posting(self, posting: JobPosting, profile: ApplicantProfile, preferences: SearchPreferences) -> FitAssessment:
        # First-seen and publication dates are excluded: recency has a
        # separate ranking key and cannot change the qualification score.
        payload = posting.model_dump_json(exclude={"posted_at", "updated_at", "first_seen_at", "source_urls", "date_source", "date_checked_at"})
        fit_preferences = preferences.model_dump_json(include={"target_titles", "location", "country", "include_remote", "open_to_relocation"})
        return self._cached_fit(profile.model_dump_json(), fit_preferences, payload, utc_now().strftime("%Y-%m"))

    def fit_for(self, job_id: str) -> FitAssessment:
        posting = self.posting(job_id)
        profile, _ = self.profile()
        return self.assess_posting(posting, profile, self.preferences())

    def documents(self) -> list[dict]:
        with self.connection() as db:
            rows = db.execute("SELECT * FROM documents ORDER BY created_at DESC").fetchall()
        return [self._document_record(row) for row in rows]

    def document(self, document_id: str) -> dict:
        with self.connection() as db:
            row = db.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
        if row is None:
            raise WorkspaceError("This saved document could not be found.")
        return self._document_record(row)

    @staticmethod
    def _document_record(row) -> dict:
        checks = json.loads(row["checks"])
        return DocumentVersion.model_validate(dict(row) | {"checks": checks, "kind": checks.get("kind", "resume")}).model_dump(mode="json")

    def document_path(self, document_id: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{32}", document_id):
            raise WorkspaceError("Invalid document identifier.")
        with self.connection() as db:
            row = db.execute("SELECT relative_path,sha256 FROM documents WHERE id=?", (document_id,)).fetchone()
        if row is None:
            raise WorkspaceError("This saved document could not be found.")
        expected = row["relative_path"]
        if expected not in {f"documents/{document_id}/Resume.pdf", f"documents/{document_id}/CoverLetter.pdf"}:
            raise WorkspaceError("The saved document location is invalid.")
        candidate = self.root / expected
        path = candidate.resolve()
        if (not path.is_relative_to(self.root) or not candidate.is_file() or candidate.is_symlink()
                or any(folder.is_symlink() or folder.is_junction() for folder in (candidate.parent, candidate.parent.parent))):
            raise WorkspaceError("The saved document is missing.")
        if _sha256(path) != row["sha256"]:
            raise WorkspaceError("The saved PDF no longer matches its verified version.")
        return path

    def insert_document(self, db, document_id: str, job_id: str | None, profile_revision: int, checks: dict) -> dict:
        if not re.fullmatch(r"[0-9a-f]{32}", document_id):
            raise WorkspaceError("Invalid document identifier.")
        kind = checks.get("kind", "resume")
        filename = "CoverLetter.pdf" if kind == "cover_letter" else "Resume.pdf"
        expected = f"documents/{document_id}/{filename}"
        path = (self.root / expected).resolve()
        if not path.is_relative_to(self.root) or not path.is_file() or _sha256(path) != checks.get("pdf_sha256"):
            raise WorkspaceError("The generated file did not match its checks.")
        timestamp = utc_now().isoformat()
        db.execute("INSERT INTO documents VALUES (?,?,?,?,?,?,?)",
                   (document_id, job_id, profile_revision, expected, checks["pdf_sha256"], timestamp, _json(checks)))
        return DocumentVersion(id=document_id, kind=kind, job_id=job_id, profile_revision=profile_revision,
                               relative_path=expected, sha256=checks["pdf_sha256"], created_at=timestamp,
                               checks=checks).model_dump(mode="json")

    def add_document(self, document_id: str, job_id: str | None, profile_revision: int, checks: dict) -> dict:
        with self.connection() as db, db:
            return self.insert_document(db, document_id, job_id, profile_revision, checks)

    def snapshot(self) -> dict:
        with self.connection() as db:
            db.execute("BEGIN")
            row = db.execute("SELECT * FROM profile WHERE id=1").fetchone()
            profile = ApplicantProfile.model_validate_json(row["payload"])
            preferences = SearchPreferences.model_validate_json(db.execute("SELECT value FROM settings WHERE key='preferences'").fetchone()[0])
            step = int(db.execute("SELECT value FROM settings WHERE key='onboarding'").fetchone()[0])
            jobs = [self._record(item) for item in db.execute("SELECT * FROM jobs WHERE state!='removed' ORDER BY rowid DESC")]
            documents = [self._document_record(item) for item in db.execute("SELECT * FROM documents ORDER BY created_at DESC")]
            revision = row["revision"]
        ranked = []
        for record in jobs:
            posting = self._posting_record(record)
            fit = self.assess_posting(posting, profile, preferences)
            record["fit"] = fit.model_dump(mode="json", exclude={"matches", "reasons"})
            ranked.append((priority_key(posting, fit), record))
        return {"profile": profile.model_dump(mode="json"), "revision": revision,
                "preferences": preferences.model_dump(mode="json"), "onboarding_step": step,
                "jobs": [record for _, record in sorted(ranked, key=lambda pair: pair[0])], "documents": documents}

    def backup(self) -> str:
        # Read in one transaction so concurrently applied jobs and profile
        # edits cannot produce a partially consistent record snapshot.
        with self.connection() as db:
            db.execute("BEGIN")
            profile = json.loads(db.execute("SELECT payload FROM profile WHERE id=1").fetchone()[0])
            preferences = json.loads(db.execute("SELECT value FROM settings WHERE key='preferences'").fetchone()[0])
            step = int(db.execute("SELECT value FROM settings WHERE key='onboarding'").fetchone()[0])
            records = [self._record(row) for row in db.execute("SELECT * FROM jobs")]
        payload = {"profile": profile, "preferences": preferences, "onboarding_step": step, "jobs": records}
        return _json({"edition": EDITION, "schema": SCHEMA, "payload": payload,
                      "sha256": hashlib.sha256(_json(payload).encode()).hexdigest()})

    @staticmethod
    def _backup_data(value: str) -> tuple[ApplicantProfile, SearchPreferences, int, list]:
        if len(value.encode("utf-8")) > _MAX_BACKUP:
            raise WorkspaceError("The backup is too large for this version.")
        try:
            data = json.loads(value)
            payload = data["payload"]
            if data["edition"] != EDITION or data["schema"] not in {1, 2, SCHEMA}:
                raise ValueError
            if data["sha256"] != hashlib.sha256(_json(payload).encode()).hexdigest():
                raise ValueError
            profile = ApplicantProfile.model_validate(payload["profile"])
            preferences = SearchPreferences.model_validate(payload["preferences"])
            step = payload["onboarding_step"]
            if type(step) is not int or not 0 <= step <= 4 or len(payload["jobs"]) > 10000:
                raise ValueError
            records = []
            for record in payload["jobs"]:
                job_id, state = record["id"], record["state"]
                if not re.fullmatch(r"[0-9a-f]{32}", job_id) or state not in {"opportunity", "applied", "removed"}:
                    raise ValueError
                job = JobPosting.model_validate({k: v for k, v in record.items()
                                                 if k not in {"id", "state", "applied_at"}})
                applied_at = record.get("applied_at")
                if applied_at is not None:
                    from datetime import datetime
                    applied_at = datetime.fromisoformat(applied_at).isoformat()
                records.append((job_id, state, applied_at, job))
        except (KeyError, TypeError, AttributeError, ValueError, OverflowError) as exc:
            raise WorkspaceError("The backup is invalid, altered or from an incompatible application.") from exc
        return profile, preferences, step, records

    def preview_backup(self, value: str) -> dict:
        profile, _, _, records = self._backup_data(value)
        return {"profile_name": profile.name, "jobs": len(records),
                "applied": sum(state == "applied" for _, state, _, _ in records)}

    def restore_backup(self, value: str, *, expected_revision: int) -> int:
        profile, preferences, step, records = self._backup_data(value)
        with self.connection() as db, db:
            db.execute("BEGIN IMMEDIATE")
            changed = db.execute("UPDATE profile SET revision=revision+1,payload=? WHERE id=1 AND revision=?",
                                 (_json(profile.model_dump(mode="json")), expected_revision)).rowcount
            if changed != 1:
                raise RevisionConflict("The profile changed since you previewed the backup.")
            db.execute("UPDATE settings SET value=? WHERE key='preferences'", (_json(preferences.model_dump(mode="json")),))
            db.execute("UPDATE settings SET value=? WHERE key='onboarding'", (str(step),))
            for job_id, state, applied_at, posting in records:
                restored_id, created = self._put_job(db, posting, job_id)
                current = db.execute("SELECT state FROM jobs WHERE id=?", (restored_id,)).fetchone()["state"]
                if created or state == "applied" or (state == "removed" and current == "opportunity"):
                    db.execute("UPDATE jobs SET state=?,applied_at=? WHERE id=?",
                               (state, applied_at if state == "applied" else None, restored_id))
                    if state != "opportunity" and current != state:
                        db.execute("INSERT INTO application_events(job_id,state,occurred_at) VALUES (?,?,?)",
                                   (restored_id, state, applied_at or utc_now().isoformat()))
        return expected_revision + 1
