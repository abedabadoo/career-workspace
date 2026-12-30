"""Loopback API and web interface for the public desktop application."""
from __future__ import annotations

import os

# The public process has no tracing SDK, exporter or reporting destination.
os.environ["OTEL_SDK_DISABLED"] = "true"
os.environ["FASTAPI_OTEL_AUTO_CONFIGURE"] = "false"

from pathlib import Path
import secrets
import subprocess
import sys
import threading
import webbrowser
from urllib.parse import urlsplit

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import Field

from career_core.discovery import GreenhouseProvider
from career_core.postings import JobPosting, requirements
from career_core.profile import ApplicantProfile, LocalModel, SearchPreferences, suggest_profile
from career_core.workspace import RevisionConflict, Workspace, WorkspaceError
from resume_engine.importing import MAX_BYTES, inspect_document
from . import EDITION, VERSION
from .documents import DocumentError, build_verified_resume
from .hardware import inspect_hardware


class SessionRequest(LocalModel):
    launch_token: str = Field(max_length=256)


class ProfileUpdate(LocalModel):
    expected_revision: int = Field(ge=0)
    profile: ApplicantProfile


class StepUpdate(LocalModel):
    step: int = Field(ge=0, le=4)


class ProfileText(LocalModel):
    text: str = Field(max_length=250000)


class ManualJob(LocalModel):
    url: str = Field(max_length=3000)
    company: str = Field(max_length=250)
    title: str = Field(max_length=250)
    location: str = Field(default="", max_length=300)
    description: str = Field(default="", max_length=40000)


class StateUpdate(LocalModel):
    state: str = Field(pattern=r"^(opportunity|applied|removed)$")


class ResumeRequest(LocalModel):
    expected_revision: int = Field(ge=0)
    job_id: str | None = Field(default=None, max_length=80)


class SearchRequest(LocalModel):
    boards: list[str] | None = Field(default=None, max_length=5)


class BackupInput(LocalModel):
    backup: str = Field(max_length=20 * 1024 * 1024)


class BackupRestore(BackupInput):
    expected_revision: int = Field(ge=0)


def create_app(workspace: Workspace, origin: str, *, launch_token: str) -> FastAPI:
    parsed = urlsplit(origin)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or parsed.port is None:
        raise ValueError("The local application must use its own loopback origin.")
    if not launch_token:
        raise ValueError("A local launch token is required.")
    app = FastAPI(
        title="Career Workspace", version=VERSION, docs_url=None, redoc_url=None, openapi_url=None,
        telemetry={"tracing": False, "metrics": False, "logs": False,
                   "operation_spans": False, "auto_configure": False},
    )
    session = secrets.token_urlsafe(32)
    session_cookie = f"career_workspace_{parsed.port}"
    opened = False
    session_lock = threading.Lock()
    search_lock = threading.Lock()
    document_lock = threading.Lock()
    web_root = Path(__file__).with_name("web")

    @app.middleware("http")
    async def local_boundary(request: Request, call_next):
        if request.headers.get("host") != parsed.netloc:
            return JSONResponse({"detail": "This application only accepts its local address."}, status_code=403)
        cross_origin = request.headers.get("origin")
        if cross_origin is not None and cross_origin != origin:
            return JSONResponse({"detail": "The requesting page is not the local workspace."}, status_code=403)
        if request.url.path.startswith("/api/"):
            if request.headers.get("sec-fetch-site") == "cross-site":
                return JSONResponse({"detail": "External pages cannot access the workspace."}, status_code=403)
            if request.method not in {"GET", "HEAD"} and cross_origin != origin:
                return JSONResponse({"detail": "Open the local workspace before changing data."}, status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        )
        return response

    def require_session(request: Request) -> None:
        supplied = request.cookies.get(session_cookie, "")
        if not secrets.compare_digest(supplied.encode(), session.encode()):
            raise HTTPException(status_code=401, detail="Open the application from its local launcher.")

    protected = [Depends(require_session)]

    @app.exception_handler(RevisionConflict)
    async def conflict(_request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(WorkspaceError)
    async def workspace_error(_request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.exception_handler(DocumentError)
    async def document_error(_request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.exception_handler(RequestValidationError)
    async def request_error(_request, exc):
        fields = [".".join(str(part) for part in error["loc"] if part != "body") for error in exc.errors()]
        return JSONResponse({"detail": "Review the highlighted input fields.", "fields": fields}, status_code=422)

    @app.get("/")
    def index():
        return FileResponse(web_root / "index.html")

    app.mount("/assets", StaticFiles(directory=web_root), name="assets")

    @app.get("/api/health")
    def health():
        return {"ok": True, "version": VERSION, "edition": EDITION}

    @app.post("/api/session")
    def start_session(body: SessionRequest, response: Response):
        nonlocal opened
        with session_lock:
            if opened or not secrets.compare_digest(body.launch_token.encode(), launch_token.encode()):
                raise HTTPException(status_code=401, detail="Restart the local application to open a new session.")
            opened = True
        response.set_cookie(session_cookie, session, httponly=True, samesite="strict", path="/api")
        return {"ok": True}

    @app.get("/api/state", dependencies=protected)
    def state():
        return workspace.snapshot()

    @app.put("/api/profile", dependencies=protected)
    def update_profile(body: ProfileUpdate):
        revision = workspace.save_profile(body.profile, expected_revision=body.expected_revision)
        return {"revision": revision}

    @app.post("/api/profile/suggest", dependencies=protected)
    def suggest(body: ProfileText):
        profile, warnings = suggest_profile(body.text)
        return {"profile": profile, "warnings": warnings}

    @app.post("/api/profile/inspect", dependencies=protected)
    async def inspect(request: Request, filename: str):
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > MAX_BYTES:
                raise HTTPException(status_code=413, detail="Choose a PDF or DOCX under 10 MB.")
            data.extend(chunk)
        try:
            result = inspect_document(filename, bytes(data))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        profile, warnings = suggest_profile(result["text"])
        return {"text": result["text"], "format": result["format"], "profile": profile,
                "warnings": result["warnings"] + warnings}

    @app.put("/api/preferences", dependencies=protected)
    def preferences(body: SearchPreferences):
        workspace.save_preferences(body)
        return {"ok": True}

    @app.post("/api/onboarding", dependencies=protected)
    def onboarding(body: StepUpdate):
        workspace.set_onboarding_step(body.step)
        return {"ok": True}

    @app.get("/api/hardware", dependencies=protected)
    def hardware():
        return inspect_hardware(workspace.root)

    @app.post("/api/jobs", dependencies=protected)
    def manual_job(body: ManualJob):
        try:
            posting = JobPosting(**body.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Enter a public job URL, company and role title.") from exc
        job_id, created = workspace.put_job(posting)
        return {"id": job_id, "created": created}

    @app.get("/api/jobs/{job_id}/requirements", dependencies=protected)
    def job_requirements(job_id: str):
        job = workspace.job(job_id)
        return {"requirements": requirements(job["description"])}

    @app.post("/api/jobs/{job_id}/state", dependencies=protected)
    def change_job(job_id: str, body: StateUpdate):
        workspace.set_job_state(job_id, body.state)
        return {"ok": True}

    @app.post("/api/jobs/{job_id}/open", dependencies=protected)
    def open_job(job_id: str):
        job = workspace.job(job_id)
        if not webbrowser.open_new_tab(job["url"]):
            raise WorkspaceError("The default browser could not be opened. Use the posting link in the role review.")
        return {"ok": True}

    @app.post("/api/search/greenhouse", dependencies=protected)
    def search(body: SearchRequest):
        boards = body.boards if body.boards is not None else workspace.preferences().greenhouse_boards[:5]
        try:
            boards = SearchPreferences(greenhouse_boards=boards).greenhouse_boards
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Enter valid Greenhouse board names.") from exc
        if not boards:
            raise WorkspaceError("Add at least one public Greenhouse board name in Settings.")
        if not search_lock.acquire(blocking=False):
            raise RevisionConflict("A board search is already running.")
        results = []
        try:
            with httpx.Client(timeout=12, follow_redirects=False, trust_env=False,
                              headers={"User-Agent": "CareerWorkspace/0.0.1", "Accept": "application/json"}) as client:
                provider = GreenhouseProvider(client)
                for board in boards[:5]:
                    result = provider.search(board)
                    created = sum(workspace.put_job(job)[1] for job in result.jobs)
                    results.append({"board": result.board, "status": result.status, "message": result.message,
                                    "checked": result.checked, "new": created, "already_saved": len(result.jobs) - created,
                                    "invalid": result.invalid})
        finally:
            search_lock.release()
        return {"sources": results}

    @app.post("/api/resumes", dependencies=protected)
    def create_resume(body: ResumeRequest):
        if not document_lock.acquire(blocking=False):
            raise RevisionConflict("A document is already being built.")
        try:
            return build_verified_resume(workspace, expected_revision=body.expected_revision, job_id=body.job_id)
        finally:
            document_lock.release()

    @app.get("/api/documents/{document_id}/pdf", dependencies=protected)
    def document_pdf(document_id: str, inline: bool = False):
        path = workspace.document_path(document_id)
        return FileResponse(path, media_type="application/pdf", filename="Resume.pdf",
                            content_disposition_type="inline" if inline else "attachment")

    @app.post("/api/documents/{document_id}/open", dependencies=protected)
    def open_document(document_id: str):
        path = workspace.document_path(document_id)
        try:
            if sys.platform == "win32":
                os.startfile(str(path))
            else:
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])
        except OSError as exc:
            raise WorkspaceError("The system PDF viewer could not be opened. Download the saved PDF instead.") from exc
        return {"ok": True}

    @app.get("/api/backup", dependencies=protected)
    def download_backup():
        return Response(workspace.backup(), media_type="application/json",
                        headers={"Content-Disposition": 'attachment; filename="CareerWorkspace-backup.json"'})

    @app.post("/api/backup/preview", dependencies=protected)
    def preview_backup(body: BackupInput):
        return workspace.preview_backup(body.backup)

    @app.post("/api/backup/restore", dependencies=protected)
    def restore_backup(body: BackupRestore):
        return {"revision": workspace.restore_backup(body.backup, expected_revision=body.expected_revision)}

    @app.get("/api/updates", dependencies=protected)
    def updates():
        return {"available": False, "message": "This development build has no public update channel yet."}

    return app
