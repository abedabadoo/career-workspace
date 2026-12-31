"""Selective workspace archives and user-chosen application record synchronization."""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import threading
from uuid import uuid4
import zipfile

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from career_core.document_versions import DocumentVersion
from career_core.profile import ApplicantProfile, SearchPreferences
from career_core.postings import JobPosting, utc_now
from career_core.workspace import EDITION, RevisionConflict, Workspace, WorkspaceError, _atomic_text, _json
from resume_engine.editor_models import ResumeSettings
from .draft_store import local_directory


SCOPES = {"profile", "preferences", "applications", "documents"}
MAX_ARCHIVE = 100 * 1024 * 1024
MAGIC = b"CWARCH1\x00"


def _key(password, salt):
    return Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(password.encode())


def export_archive(workspace: Workspace, scopes: set[str], password: str = "") -> bytes:
    if not scopes or scopes - SCOPES:
        raise WorkspaceError("Select the workspace sections to export.")
    payload = {"edition": EDITION, "format": 1, "scopes": sorted(scopes)}
    files = {}
    with workspace.connection() as db:
        db.execute("BEGIN")
        if "profile" in scopes:
            payload["profile"] = json.loads(db.execute("SELECT payload FROM profile WHERE id=1").fetchone()[0])
        if "preferences" in scopes:
            payload["preferences"] = {key: json.loads(row[0]) for key in ("preferences", "resume_settings")
                                      if (row := db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone())}
        if "applications" in scopes or "documents" in scopes:
            payload["jobs"] = [workspace._record(row) for row in db.execute("SELECT * FROM jobs")]
        if "documents" in scopes:
            payload["documents"] = [workspace._document_record(row) for row in db.execute("SELECT * FROM documents")]
            for record in payload["documents"]:
                files[record["relative_path"]] = workspace.document_path(record["id"]).read_bytes()
            payload["drafts"] = [json.loads(row[0]) for row in db.execute("SELECT payload FROM resume_drafts")]
            payload["covers"] = {row[0]: json.loads(row[1]) for row in db.execute("SELECT key,value FROM settings WHERE key LIKE 'cover:%'")}
    payload["hashes"] = {path: sha256(data).hexdigest() for path, data in files.items()}
    if sum(len(content) for content in files.values()) + len(_json(payload).encode()) > MAX_ARCHIVE:
        raise WorkspaceError("This archive exceeds the 100 MiB expanded size limit.")
    stream = BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", _json(payload))
        for path, data in files.items():
            archive.writestr(path, data)
    result = stream.getvalue()
    if len(result) > MAX_ARCHIVE:
        raise WorkspaceError("This archive exceeds the 100 MiB limit.")
    if password:
        salt, nonce = os.urandom(16), os.urandom(12)
        return MAGIC + salt + nonce + AESGCM(_key(password, salt)).encrypt(nonce, result, MAGIC)
    return result


def read_archive(data: bytes, password: str = "") -> tuple[dict, dict]:
    if len(data) > MAX_ARCHIVE + 128:
        raise WorkspaceError("This archive exceeds the 100 MiB limit.")
    try:
        if data.startswith(MAGIC):
            if not password:
                raise WorkspaceError("Enter the archive password.")
            offset = len(MAGIC)
            salt, nonce = data[offset:offset+16], data[offset+16:offset+28]
            data = AESGCM(_key(password, salt)).decrypt(nonce, data[offset+28:], MAGIC)
        with zipfile.ZipFile(BytesIO(data)) as archive:
            entries = archive.infolist()
            names = [entry.filename for entry in entries]
            if len(names) != len(set(names)) or len(names) > 20000 or sum(e.file_size for e in entries) > MAX_ARCHIVE:
                raise ValueError
            manifest = json.loads(archive.read("manifest.json"))
            if manifest["edition"] != EDITION or manifest["format"] != 1 or set(manifest["scopes"]) - SCOPES:
                raise ValueError
            if "profile" in manifest["scopes"] and "profile" not in manifest:
                raise ValueError
            hashes = manifest["hashes"]
            if set(names) != {"manifest.json", *hashes}:
                raise ValueError
            files = {}
            for name, digest in hashes.items():
                if not re.fullmatch(r"documents/[0-9a-f]{32}/(?:Resume|CoverLetter)\.pdf", name):
                    raise ValueError
                content = archive.read(name)
                if sha256(content).hexdigest() != digest or not content.startswith(b"%PDF"):
                    raise ValueError
                files[name] = content
        if "profile" in manifest:
            ApplicantProfile.model_validate(manifest["profile"])
        for key, value in manifest.get("preferences", {}).items():
            if key not in {"preferences", "resume_settings"}:
                raise ValueError
            (SearchPreferences if key == "preferences" else ResumeSettings).model_validate(value)
        for row in manifest.get("jobs", []):
            if row["state"] not in {"opportunity", "applied", "removed"} or not re.fullmatch(r"[0-9a-f]{32}", row["id"]):
                raise ValueError
            JobPosting.model_validate({key: value for key, value in row.items() if key not in {"id", "state", "applied_at"}})
        for row in manifest.get("documents", []):
            record = DocumentVersion.model_validate(row)
            if record.relative_path not in files or sha256(files[record.relative_path]).hexdigest() != record.sha256:
                raise ValueError
        return manifest, files
    except WorkspaceError:
        raise
    except Exception as exc:
        raise WorkspaceError("The archive is corrupt, incompatible or the password is incorrect.") from exc


def archive_summary(manifest):
    return {"scopes": manifest["scopes"], "jobs": len(manifest.get("jobs", [])),
            "documents": len(manifest.get("documents", [])), "drafts": len(manifest.get("drafts", [])),
            "profile_name": manifest.get("profile", {}).get("name", "")}


def restore_archive(workspace, manifest, files, scopes, expected_revision):
    if not scopes or scopes - set(manifest["scopes"]):
        raise WorkspaceError("Choose sections present in the archive.")
    staged = []
    try:
        with workspace.connection() as db, db:
            db.execute("BEGIN IMMEDIATE")
            revision = db.execute("SELECT revision FROM profile WHERE id=1").fetchone()[0]
            if revision != expected_revision:
                raise RevisionConflict("The workspace changed since the archive was previewed.")
            if "profile" in scopes:
                db.execute("UPDATE profile SET revision=revision+1,payload=? WHERE id=1", (_json(manifest["profile"]),))
            if "preferences" in scopes:
                for key, value in manifest.get("preferences", {}).items():
                    db.execute("INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, _json(value)))
            mapping = {}
            if {"applications", "documents"} & scopes:
                for row in manifest.get("jobs", []):
                    posting = JobPosting.model_validate({key: value for key, value in row.items() if key not in {"id", "state", "applied_at"}})
                    identifier, created = workspace._put_job(db, posting, row["id"])
                    mapping[row["id"]] = identifier
                    current = db.execute("SELECT state FROM jobs WHERE id=?", (identifier,)).fetchone()[0]
                    if "applications" in scopes and (created or row["state"] == "applied" or (row["state"] == "removed" and current == "opportunity")):
                        db.execute("UPDATE jobs SET state=?,applied_at=? WHERE id=?", (row["state"], row.get("applied_at") if row["state"] == "applied" else None, identifier))
                        if current != row["state"]:
                            db.execute("INSERT INTO application_events(job_id,state,occurred_at) VALUES (?,?,?)", (identifier, row["state"], row.get("applied_at") or utc_now().isoformat()))
            if "documents" in scopes:
                for item in manifest.get("documents", []):
                    record = DocumentVersion.model_validate(item)
                    existing = db.execute("SELECT sha256 FROM documents WHERE id=?", (record.id,)).fetchone()
                    if existing and existing[0] == record.sha256:
                        try:
                            workspace.document_path(record.id)
                            continue
                        except WorkspaceError:
                            # Preserve the prior database identity and recover its internal copy.
                            existing_path = local_directory(workspace.root, "documents", record.id) / Path(record.relative_path).name
                            if existing_path.is_symlink():
                                raise WorkspaceError("The saved document location is not a regular file.")
                            temporary = existing_path.with_name(".restore-" + uuid4().hex)
                            try:
                                temporary.write_bytes(files[record.relative_path])
                                temporary.replace(existing_path)
                            finally:
                                temporary.unlink(missing_ok=True)
                            continue
                    identifier = uuid4().hex if existing else record.id
                    filename = Path(record.relative_path).name
                    folder = local_directory(workspace.root, "documents", identifier)
                    path = folder / filename
                    if path.exists():
                        identifier = uuid4().hex
                        path = local_directory(workspace.root, "documents", identifier) / filename
                    with path.open("xb") as stream:
                        staged.append(path)
                        stream.write(files[record.relative_path])
                    db.execute("INSERT INTO documents VALUES (?,?,?,?,?,?,?)", (identifier, mapping.get(record.job_id), record.profile_revision,
                               f"documents/{identifier}/{filename}", record.sha256, record.created_at.isoformat(), _json(record.checks)))
                from resume_engine.editor_models import ResumeDraft
                for payload in manifest.get("drafts", []):
                    draft = ResumeDraft.model_validate(payload)
                    if db.execute("SELECT 1 FROM resume_drafts WHERE id=?", (draft.id,)).fetchone():
                        continue
                    target = draft.target.model_copy(update={"job_id": mapping.get(draft.target.job_id)})
                    draft = draft.model_copy(update={"target": target, "input_key": "imported:" + draft.id,
                                                     "preview": None, "saved_version_id": None, "saved_fingerprint": None})
                    db.execute("INSERT INTO resume_drafts VALUES (?,?,?,?,?,?,?)", (draft.id, target.job_id, draft.profile_revision, draft.input_key,
                               draft.revision, draft.model_dump_json(), draft.updated_at.isoformat()))
                for key, value in manifest.get("covers", {}).items():
                    if re.fullmatch(r"cover:[0-9a-f]{32}", key) and isinstance(value, dict):
                        value["preview"] = None
                        value["saved_id"] = None
                        value["target"]["job_id"] = mapping.get(value["target"].get("job_id"))
                        db.execute("INSERT OR IGNORE INTO settings VALUES (?,?)", (key, _json(value)))
    except Exception:
        for path in staged:
            path.unlink(missing_ok=True)
        raise
    return archive_summary(manifest)


class FolderSync:
    def __init__(self, workspace):
        self.workspace = workspace
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.thread = None

    def configuration(self):
        return {"folder": "", "enabled": False, "share_profile": False, "share_preferences": False} | self.workspace.setting("folder_sync", {})

    def configure(self, folder: str, enabled: bool, share_profile=False, share_preferences=False):
        if folder and (not Path(folder).is_absolute() or not Path(folder).is_dir()):
            raise WorkspaceError("Choose an existing absolute private synchronization folder.")
        if enabled and not folder:
            raise WorkspaceError("Choose a synchronization folder first.")
        result = {"folder": folder, "enabled": enabled, "share_profile": share_profile, "share_preferences": share_preferences}
        self.workspace.save_setting("folder_sync", result)
        return result

    def start(self):
        self.thread = threading.Thread(target=self._loop, daemon=True, name="application-folder-sync")
        self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join(3)

    def _loop(self):
        while not self.stop.wait(30):
            if self.configuration()["enabled"]:
                try:
                    self.sync()
                except (WorkspaceError, OSError, ValueError):
                    pass

    def sync(self):
        with self.lock:
            config = self.configuration()
            folder = Path(config["folder"]) if config["folder"] else None
            if folder is None or not folder.is_dir():
                raise WorkspaceError("The private synchronization folder is unavailable.")
            device = self.workspace.setting("sync_device", None)
            if not device:
                device = uuid4().hex
                self.workspace.save_setting("sync_device", device)
            base = folder / "CareerWorkspace-application-sync"
            base.mkdir(exist_ok=True)
            if base.is_symlink() or base.is_junction():
                raise WorkspaceError("Choose a regular private synchronization folder.")
            received = 0
            shared_candidates = []
            shared = {}
            with self.workspace.connection() as db, db:
                db.execute("BEGIN IMMEDIATE")
                for path in sorted(base.glob("*.json")):
                    if path.stem == device or path.is_symlink() or path.stat().st_size > 20 * 1024 * 1024:
                        continue
                    try:
                        payload = json.loads(path.read_text(encoding="utf-8"))
                        if payload["edition"] != EDITION or payload["format"] != 1 or len(payload["events"]) > 10000:
                            continue
                        offered = payload.get("shared", {})
                        if re.fullmatch(r"[0-9a-f]{32}", path.stem) and offered:
                            local_profile = json.loads(db.execute("SELECT payload FROM profile WHERE id=1").fetchone()[0])
                            local_preferences = json.loads(db.execute("SELECT value FROM settings WHERE key='preferences'").fetchone()[0])
                            scopes = []
                            if "profile" in offered and ApplicantProfile.model_validate(offered["profile"]).model_dump(mode="json") != local_profile:
                                scopes.append("profile")
                            if "preferences" in offered and SearchPreferences.model_validate(offered["preferences"]).model_dump(mode="json") != local_preferences:
                                scopes.append("preferences")
                            if scopes:
                                shared_candidates.append({"device": path.stem, "scopes": scopes, "profile_name": offered.get("profile", {}).get("name", "")})
                        for record in payload["events"]:
                            posting = JobPosting.model_validate(record["posting"])
                            state = record["state"]
                            stamp = datetime.fromisoformat(record["at"]).astimezone(timezone.utc).isoformat()
                            if state not in {"opportunity", "applied", "removed"}:
                                continue
                            identifier, _ = self.workspace._put_job(db, posting)
                            latest = db.execute("SELECT state,occurred_at FROM application_events WHERE job_id=? ORDER BY occurred_at DESC,id DESC LIMIT 1", (identifier,)).fetchone()
                            if latest and (latest["occurred_at"], latest["state"]) >= (stamp, state):
                                continue
                            db.execute("UPDATE jobs SET state=?,applied_at=? WHERE id=?", (state, stamp if state == "applied" else None, identifier))
                            db.execute("INSERT INTO application_events(job_id,state,occurred_at) VALUES (?,?,?)", (identifier, state, stamp))
                            received += 1
                    except (OSError, ValueError, KeyError, TypeError):
                        continue
                rows = db.execute("SELECT j.payload,e.state,e.occurred_at FROM application_events e JOIN jobs j ON j.id=e.job_id WHERE e.id=(SELECT id FROM application_events WHERE job_id=j.id ORDER BY occurred_at DESC,id DESC LIMIT 1)").fetchall()
                events = [{"posting": json.loads(row["payload"]), "state": row["state"], "at": row["occurred_at"]} for row in rows]
                if config["share_profile"]:
                    shared["profile"] = json.loads(db.execute("SELECT payload FROM profile WHERE id=1").fetchone()[0])
                if config["share_preferences"]:
                    shared["preferences"] = json.loads(db.execute("SELECT value FROM settings WHERE key='preferences'").fetchone()[0])
            _atomic_text(base / f"{device}.json", _json({"edition": EDITION, "format": 1, "events": events, "shared": shared}))
            result = {"received": received, "published": len(events), "checked_at": utc_now().isoformat(), "shared_candidates": shared_candidates}
            self.workspace.save_setting("folder_sync_status", result)
            return result

    def adopt(self, device, scopes, expected_revision):
        if not re.fullmatch(r"[0-9a-f]{32}", device) or not scopes or set(scopes) - {"profile", "preferences"}:
            raise WorkspaceError("Choose a valid synchronized profile or preferences.")
        with self.lock:
            folder = self.configuration()["folder"]
            if not folder:
                raise WorkspaceError("Choose a private synchronization folder.")
            path = Path(folder) / "CareerWorkspace-application-sync" / (device + ".json")
            if not path.is_file() or path.is_symlink() or path.stat().st_size > 20 * 1024 * 1024:
                raise WorkspaceError("The synchronized copy is unavailable.")
            payload = json.loads(path.read_text(encoding="utf-8"))
            if payload.get("edition") != EDITION or payload.get("format") != 1 or not set(scopes) <= set(payload.get("shared", {})):
                raise WorkspaceError("The selected shared sections are unavailable.")
            offered = payload["shared"]
            with self.workspace.connection() as db, db:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT revision FROM profile WHERE id=1").fetchone()[0] != expected_revision:
                    raise RevisionConflict("The profile changed since the shared copy was reviewed.")
                if "profile" in scopes:
                    profile = ApplicantProfile.model_validate(offered["profile"])
                    db.execute("UPDATE profile SET revision=revision+1,payload=? WHERE id=1", (_json(profile.model_dump(mode="json")),))
                if "preferences" in scopes:
                    preferences = SearchPreferences.model_validate(offered["preferences"])
                    db.execute("UPDATE settings SET value=? WHERE key='preferences'", (_json(preferences.model_dump(mode="json")),))
            return {"adopted": sorted(scopes)}
