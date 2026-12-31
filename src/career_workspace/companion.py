"""Explicit pairing for the optional active-tab Chrome companion."""
from hashlib import sha256
import re
import secrets
import threading
import time

from career_core.postings import JobPosting
from career_core.workspace import WorkspaceError


class Companion:
    def __init__(self, workspace, origin):
        self.workspace = workspace
        self.origin = origin
        self.lock = threading.Lock()
        self.pending = None

    def issue(self):
        code = secrets.token_urlsafe(18)
        with self.lock:
            self.pending = (code, time.monotonic()+300)
        return {"code": code, "origin": self.origin, "expires_seconds": 300}

    def exchange(self, code, extension):
        if not re.fullmatch(r"[a-p]{32}", extension):
            raise WorkspaceError("Invalid Chrome extension identity.")
        with self.lock:
            if not self.pending or self.pending[1] < time.monotonic() or not secrets.compare_digest(code, self.pending[0]):
                raise WorkspaceError("The pairing code is invalid or expired.")
            self.pending = None
        token = secrets.token_urlsafe(32)
        self.workspace.save_setting("companion_pair", {"extension": extension, "hash": sha256(token.encode()).hexdigest()})
        return {"token": token}

    def allowed(self, token, extension):
        saved = self.workspace.setting("companion_pair", {})
        return saved.get("extension") == extension and secrets.compare_digest(saved.get("hash", ""), sha256(token.encode()).hexdigest())

    def revoke(self):
        with self.lock:
            self.pending = None
        self.workspace.save_setting("companion_pair", {})
        return {"revoked": True}

    def capture(self, body, applied=False):
        posting = JobPosting(url=body.url, title=body.title, company=body.company, description=body.description, source="chrome")
        identifier, created = self.workspace.put_job(posting)
        if applied:
            self.workspace.set_job_state(identifier, "applied")
        return {"id": identifier, "new": created, "applied": applied}
