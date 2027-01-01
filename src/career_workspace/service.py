"""Loopback API and web interface for the public desktop application."""
from __future__ import annotations

import os
import base64

# The public process has no tracing SDK, exporter or reporting destination.
os.environ["OTEL_SDK_DISABLED"] = "true"
os.environ["FASTAPI_OTEL_AUTO_CONFIGURE"] = "false"

from pathlib import Path
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import secrets
import re
import json
import platform
import subprocess
import sys
import threading
import webbrowser
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import Field, ValidationError

from career_core.catalog import starter_boards
from career_core.discovery import SourceSpec
from career_core.postings import JobPosting, requirements
from career_core.profile import ApplicantProfile, LocalModel, SearchPreferences, suggest_profile
from career_core.profile_transfer import inspect_profile_json
from career_core.workspace import RevisionConflict, Workspace, WorkspaceError, SCHEMA
from resume_engine.editor_models import DraftEdits, DraftRequest, ResumeSettings
from resume_engine.importing import MAX_BYTES, inspect_document
from . import EDITION, VERSION
from .cover import CoverEdit, CoverRequest, CoverRewrite, CoverSave, CoverStore
from .companion import Companion
from .documents import DocumentError, build_verified_resume
from .draft_store import DraftStore
from .editor_engine import review_items
from .editor_tasks import ResumeWorker, preview_image
from .exports import export_pdf, export_records, open_document_folder, suggested_path
from .model_manager import ModelManager, ModelSelection
from .user_endpoint import EndpointConfig
from .monitor import DiscoveryMonitor
from .mail import MailService, parse_eml
from .portability import FolderSync, archive_summary, export_archive, read_archive, restore_archive
from .updates import Updater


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
    posted_at: str | None = Field(default=None, max_length=30)


class StateUpdate(LocalModel):
    state: str = Field(pattern=r"^(opportunity|applied|removed)$")


class ResumeRequest(LocalModel):
    expected_revision: int = Field(ge=0)
    job_id: str | None = Field(default=None, max_length=80)


class DraftOperation(LocalModel):
    expected_revision: int = Field(ge=1)


class SaveDraftRequest(DraftOperation):
    reviewed_ids: list[str] = Field(default_factory=list, max_length=600)


class ExportRequest(LocalModel):
    path: str = Field(min_length=1, max_length=2000)
    overwrite: bool = False


class SearchRequest(LocalModel):
    boards: list[str] | None = Field(default=None, max_length=5)


class MonitorRequest(LocalModel):
    enabled: bool


class CleanupRequest(LocalModel):
    days: int = Field(default=7, ge=1, le=365)


class BackupInput(LocalModel):
    backup: str = Field(max_length=20 * 1024 * 1024)


class BackupRestore(BackupInput):
    expected_revision: int = Field(ge=0)


class ArchiveExport(LocalModel):
    scopes: set[str]
    password: str = Field(default="", max_length=256)


class ArchiveImport(ArchiveExport):
    archive: str = Field(max_length=140 * 1024 * 1024)
    expected_revision: int = Field(default=0, ge=0)


class SyncConfig(LocalModel):
    folder: str = Field(default="", max_length=2000)
    enabled: bool = False
    share_profile: bool = False
    share_preferences: bool = False


class SyncAdopt(LocalModel):
    device: str = Field(max_length=32)
    scopes: set[str]
    expected_revision: int = Field(ge=0)


class MailConnect(LocalModel):
    provider: str
    client_id: str = Field(default="", max_length=500)
    client_secret: str = Field(default="", max_length=500)


class UpdatePreferences(LocalModel):
    channel: str = "stable"
    automatic: bool = False


class UpdateInstall(LocalModel):
    version: str = Field(max_length=80)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class CompanionExchange(LocalModel):
    code: str = Field(max_length=128)
    extension: str = Field(max_length=32)


class CompanionCapture(LocalModel):
    url: str = Field(max_length=3000)
    title: str = Field(min_length=1, max_length=250)
    company: str = Field(min_length=1, max_length=250)
    description: str = Field(default="", max_length=40000)
    applied: bool = False


def create_app(workspace: Workspace, origin: str, *, launch_token: str) -> FastAPI:
    parsed = urlsplit(origin)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or parsed.port is None:
        raise ValueError("The local application must use its own loopback origin.")
    if not launch_token:
        raise ValueError("A local launch token is required.")
    monitor = DiscoveryMonitor(workspace)
    drafts = DraftStore(workspace)
    covers = CoverStore(workspace)
    folder_sync = FolderSync(workspace)
    mail = MailService(workspace, origin)
    updater = Updater(workspace)
    companion = Companion(workspace, origin)
    models = ModelManager(workspace)
    resume_worker = ResumeWorker(drafts, writer_provider=models.writer_provider, model_id=models.model_id)
    monitor.on_complete = resume_worker.schedule_auto

    @asynccontextmanager
    async def lifespan(_app):
        resume_worker.start()
        monitor.start()
        folder_sync.start()
        try:
            yield
        finally:
            monitor.close()
            resume_worker.close()
            models.close()
            folder_sync.close()

    app = FastAPI(
        title="Career Workspace", version=VERSION, docs_url=None, redoc_url=None, openapi_url=None,
        lifespan=lifespan,
        telemetry={"tracing": False, "metrics": False, "logs": False,
                   "operation_spans": False, "auto_configure": False},
    )
    session = secrets.token_urlsafe(32)
    session_cookie = f"career_workspace_{parsed.port}"
    opened = False
    session_lock = threading.Lock()
    document_lock = threading.Lock()
    web_root = Path(__file__).with_name("web")

    def renew_launch():
        nonlocal opened, launch_token, session
        with session_lock:
            opened = False
            launch_token = secrets.token_urlsafe(32)
            session = secrets.token_urlsafe(32)
            return launch_token

    # Only the local launcher can renew the one-use token after a native window failure.
    app.state.renew_launch = renew_launch

    @app.middleware("http")
    async def local_boundary(request: Request, call_next):
        outlook_callback = (request.method == "GET" and request.url.path == "/api/mail/oauth/callback"
                            and request.headers.get("host") == f"localhost:{parsed.port}")
        if request.headers.get("host") != parsed.netloc and not outlook_callback:
            return JSONResponse({"detail": "This application only accepts its local address."}, status_code=403)
        cross_origin = request.headers.get("origin")
        extension_route = request.url.path.startswith("/api/companion/extension/")
        extension_origin = bool(cross_origin and re.fullmatch(r"chrome-extension://[a-p]{32}", cross_origin))
        if cross_origin is not None and cross_origin != origin and not (extension_route and extension_origin):
            return JSONResponse({"detail": "The requesting page is not the local workspace."}, status_code=403)
        if request.url.path.startswith("/api/"):
            if request.headers.get("sec-fetch-site") == "cross-site" and not extension_route and not (request.method == "GET" and request.url.path == "/api/mail/oauth/callback"):
                return JSONResponse({"detail": "External pages cannot access the workspace."}, status_code=403)
            if request.method not in {"GET", "HEAD"} and cross_origin != origin and not extension_route:
                return JSONResponse({"detail": "Open the local workspace before changing data."}, status_code=403)
        if extension_route and request.method == "OPTIONS" and extension_origin:
            return Response(status_code=204, headers={"Access-Control-Allow-Origin": cross_origin,
                            "Access-Control-Allow-Headers": "Content-Type, Authorization, X-Extension-Id",
                            "Access-Control-Allow-Methods": "POST, OPTIONS"})
        response = await call_next(request)
        if extension_route and extension_origin:
            response.headers["Access-Control-Allow-Origin"] = cross_origin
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
        build = {}
        if getattr(sys, "frozen", False):
            try:
                build = json.loads((Path(sys._MEIPASS) / "release-build.json").read_text(encoding="utf-8"))
            except (OSError, ValueError, AttributeError):
                pass
        return {"ok": True, "version": VERSION, "edition": EDITION, "protocol": 1, "schema": SCHEMA,
                "build": build.get("build", "source"), "platform": platform.system(), "architecture": platform.machine()}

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
        return workspace.snapshot() | {"search": monitor.snapshot()}

    @app.put("/api/profile", dependencies=protected)
    def update_profile(body: ProfileUpdate):
        revision = workspace.save_profile(body.profile, expected_revision=body.expected_revision)
        warnings = ["Some experience entries share the same company, title and dates. Review possible duplicate roles."] if body.profile.duplicate_roles() else []
        return {"revision": revision, "warnings": warnings}

    @app.post("/api/profile/suggest", dependencies=protected)
    def suggest(body: ProfileText):
        profile, warnings = suggest_profile(body.text)
        return {"profile": profile, "warnings": warnings}

    @app.get("/api/profile/export", dependencies=protected)
    def export_profile():
        profile, _ = workspace.profile()
        return Response(profile.model_dump_json(indent=2), media_type="application/json",
                        headers={"Content-Disposition": "attachment; filename=CareerWorkspace-profile.json"})

    @app.post("/api/profile/inspect", dependencies=protected)
    async def inspect(request: Request, filename: str):
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > MAX_BYTES:
                raise HTTPException(status_code=413, detail="Choose a PDF, DOCX or profile JSON under 10 MB.")
            data.extend(chunk)
        try:
            if Path(filename).suffix.lower() == ".json":
                return inspect_profile_json(bytes(data))
            result = inspect_document(filename, bytes(data))
        except ValidationError as exc:
            fields = [".".join(map(str, item["loc"])) or "profile" for item in exc.errors()[:4]]
            raise HTTPException(status_code=422, detail="The profile contains unsupported or invalid fields (" + ", ".join(fields) + ").") from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        profile, warnings = suggest_profile(result["text"])
        return {"text": result["text"], "format": result["format"], "profile": profile,
                "warnings": result["warnings"] + warnings}

    @app.put("/api/preferences", dependencies=protected)
    def preferences(body: SearchPreferences):
        workspace.save_preferences(body)
        monitor.preferences_changed()
        return {"ok": True}

    @app.post("/api/onboarding", dependencies=protected)
    def onboarding(body: StepUpdate):
        workspace.set_onboarding_step(body.step)
        return {"ok": True}

    @app.get("/api/hardware", dependencies=protected)
    def hardware():
        return models.hardware(force=True)

    @app.get("/api/models", dependencies=protected)
    def model_status(inspect: bool = False):
        return models.status(force=inspect)

    @app.put("/api/models/selection", dependencies=protected)
    def select_model(body: ModelSelection):
        return models.select(body)

    @app.post("/api/models/endpoint", dependencies=protected)
    def test_model_endpoint(body: EndpointConfig):
        return models.configure_endpoint(body)

    @app.delete("/api/models/endpoint", dependencies=protected)
    def disconnect_model_endpoint():
        return models.disconnect_endpoint()

    @app.post("/api/models/install", dependencies=protected)
    def install_model(body: ModelSelection):
        return models.install(body)

    @app.post("/api/models/calibrate", dependencies=protected)
    def calibrate_model(body: ModelSelection):
        return models.calibrate(body)

    @app.post("/api/models/tasks/{task_id}/cancel", dependencies=protected)
    def cancel_model_task(task_id: str):
        return models.cancel(task_id)

    @app.delete("/api/models/{model_id}", dependencies=protected)
    def remove_model(model_id: str):
        return models.remove(model_id)

    @app.post("/api/models/unload", dependencies=protected)
    def unload_model():
        return models.unload()

    @app.post("/api/jobs", dependencies=protected)
    def manual_job(body: ManualJob):
        try:
            fields = body.model_dump()
            if body.posted_at:
                fields["posted_at"] = datetime.strptime(body.posted_at, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            else:
                fields["posted_at"] = None
            posting = JobPosting(**fields)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Enter a public job URL, company, role title and valid posting date if known.") from exc
        job_id, created = workspace.put_job(posting)
        return {"id": job_id, "created": created}

    @app.get("/api/jobs/{job_id}/requirements", dependencies=protected)
    def job_requirements(job_id: str):
        job = workspace.job(job_id)
        return {"requirements": requirements(job["description"])}

    @app.get("/api/jobs/{job_id}/fit", dependencies=protected)
    def job_fit(job_id: str):
        return workspace.fit_for(job_id)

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

    @app.post("/api/jobs/cleanup", dependencies=protected)
    def cleanup_jobs(body: CleanupRequest):
        return {"removed": workspace.remove_old_jobs(body.days)}

    @app.get("/api/search/catalog", dependencies=protected)
    def board_catalog():
        return {"boards": starter_boards()}

    @app.get("/api/search/status", dependencies=protected)
    def search_status():
        return monitor.snapshot()

    @app.post("/api/search", dependencies=protected)
    def start_search():
        accepted = monitor.request_search()
        return {"accepted": accepted, **monitor.snapshot()}

    @app.post("/api/search/cancel", dependencies=protected)
    def cancel_search():
        monitor.cancel()
        return {"ok": True}

    @app.put("/api/search/monitor", dependencies=protected)
    def configure_monitor(body: MonitorRequest):
        current = workspace.preferences()
        if body.enabled and not (current.greenhouse_boards or current.lever_boards or current.lever_eu_boards or current.ashby_boards):
            raise WorkspaceError("Add a public job board in Settings before starting monitoring.")
        workspace.save_preferences(current.model_copy(update={"monitoring_enabled": body.enabled}))
        monitor.preferences_changed()
        return monitor.snapshot()

    @app.post("/api/search/problems/resolve-all", dependencies=protected)
    def resolve_problems():
        return {"resolved": workspace.resolve_source_problems()}

    @app.post("/api/search/greenhouse", dependencies=protected)
    def search_greenhouse(body: SearchRequest):
        boards = body.boards if body.boards is not None else workspace.preferences().greenhouse_boards[:5]
        try:
            boards = SearchPreferences(greenhouse_boards=boards).greenhouse_boards
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Enter valid Greenhouse board names.") from exc
        if not boards:
            raise WorkspaceError("Add at least one public Greenhouse board name in Settings.")
        return {"sources": monitor.run_once([SourceSpec("greenhouse", board) for board in boards[:5]])}

    @app.post("/api/resumes", dependencies=protected)
    def create_resume(body: ResumeRequest):
        if not document_lock.acquire(blocking=False):
            raise RevisionConflict("A document is already being built.")
        try:
            return build_verified_resume(workspace, expected_revision=body.expected_revision, job_id=body.job_id)
        finally:
            document_lock.release()

    def draft_response(draft):
        profile, revision = workspace.profile()
        return draft.model_dump(mode="json") | {"source_changed": revision != draft.profile_revision or profile != draft.source,
                                                "review_items": review_items(draft)}

    @app.get("/api/editor/settings", dependencies=protected)
    def editor_settings():
        return drafts.settings()

    @app.put("/api/editor/settings", dependencies=protected)
    def change_editor_settings(body: ResumeSettings):
        was_enabled = drafts.settings().auto_enabled
        drafts.save_settings(body)
        if body.auto_enabled and not was_enabled:
            resume_worker.schedule_auto()
        elif not body.auto_enabled:
            resume_worker.pause_automatic()
        return body

    @app.get("/api/editor/drafts", dependencies=protected)
    def resume_drafts(job_id: str | None = None):
        return {"drafts": drafts.list(job_id=job_id)}

    @app.post("/api/editor/drafts", dependencies=protected)
    def create_draft(body: DraftRequest):
        return draft_response(drafts.create(body, resume_worker.model_id()))

    @app.get("/api/editor/drafts/{draft_id}", dependencies=protected)
    def resume_draft(draft_id: str):
        return draft_response(drafts.get(draft_id))

    @app.put("/api/editor/drafts/{draft_id}", dependencies=protected)
    def edit_draft(draft_id: str, body: DraftEdits):
        try:
            return draft_response(drafts.update(draft_id, body))
        except WorkspaceError:
            raise
        except ValueError as exc:
            raise WorkspaceError("Review the draft entries and their experience associations.") from exc

    @app.post("/api/editor/drafts/{draft_id}/build", dependencies=protected)
    def build_draft(draft_id: str, body: DraftOperation):
        return resume_worker.submit(draft_id, body.expected_revision, "build")

    @app.post("/api/editor/drafts/{draft_id}/preview", dependencies=protected)
    def refresh_preview(draft_id: str, body: DraftOperation):
        return resume_worker.submit(draft_id, body.expected_revision, "preview")

    @app.get("/api/editor/drafts/{draft_id}/preview/{page}", dependencies=protected)
    def view_preview(draft_id: str, page: int, revision: int):
        return Response(preview_image(drafts, draft_id, revision, page), media_type="image/png")

    @app.post("/api/editor/drafts/{draft_id}/save", dependencies=protected)
    def save_draft_pdf(draft_id: str, body: SaveDraftRequest):
        return drafts.save_checked(draft_id, body.expected_revision, body.reviewed_ids)

    @app.get("/api/editor/tasks", dependencies=protected)
    def resume_tasks():
        return {"tasks": resume_worker.active()}

    @app.get("/api/editor/tasks/{task_id}", dependencies=protected)
    def resume_task(task_id: str):
        return resume_worker.get(task_id)

    @app.post("/api/editor/tasks/{task_id}/cancel", dependencies=protected)
    def cancel_resume_task(task_id: str):
        resume_worker.cancel(task_id)
        return {"ok": True}

    @app.get("/api/documents/{document_id}/pdf", dependencies=protected)
    def document_pdf(document_id: str, inline: bool = False):
        path = workspace.document_path(document_id)
        return FileResponse(path, media_type="application/pdf", filename=path.name,
                            content_disposition_type="inline" if inline else "attachment")

    @app.post("/api/cover", dependencies=protected)
    def create_cover(body: CoverRequest):
        with document_lock:
            return covers.create(body)

    @app.put("/api/cover/{identifier}", dependencies=protected)
    def preview_cover(identifier: str, body: CoverEdit):
        with document_lock:
            return covers.preview(identifier, body)

    @app.get("/api/cover/{identifier}", dependencies=protected)
    def reopen_cover(identifier: str):
        with document_lock:
            current = covers.get(identifier)
            return covers.preview(identifier, CoverEdit(revision=current["revision"], text=current["text"]))

    @app.post("/api/cover/{identifier}/rewrite", dependencies=protected)
    def rewrite_cover(identifier: str, body: CoverRewrite):
        with document_lock:
            return covers.rewrite(identifier, body, models)

    @app.get("/api/cover/{identifier}/preview", dependencies=protected)
    def cover_image(identifier: str, revision: int):
        with document_lock:
            return Response(covers.image(identifier, revision), media_type="image/png")

    @app.post("/api/cover/{identifier}/save", dependencies=protected)
    def save_cover(identifier: str, body: CoverSave):
        with document_lock:
            return covers.save(identifier, body)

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

    @app.get("/api/documents/{document_id}/exports", dependencies=protected)
    def document_exports(document_id: str):
        return {"suggested_path": str(suggested_path(workspace, document_id, drafts.settings().export_folder)),
                "exports": export_records(workspace, document_id)}

    @app.post("/api/documents/{document_id}/export", dependencies=protected)
    def export_document(document_id: str, body: ExportRequest):
        return export_pdf(workspace, document_id, body.path, overwrite=body.overwrite)

    @app.post("/api/documents/{document_id}/folder", dependencies=protected)
    def document_folder(document_id: str):
        open_document_folder(workspace, document_id)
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
        revision = workspace.restore_backup(body.backup, expected_revision=body.expected_revision)
        monitor.preferences_changed()
        return {"revision": revision}

    @app.get("/api/updates", dependencies=protected)
    def updates():
        return updater.check()

    @app.get("/api/updates/preferences", dependencies=protected)
    def update_preferences():
        return updater.preferences()

    @app.put("/api/updates/preferences", dependencies=protected)
    def configure_updates(body: UpdatePreferences):
        return updater.configure(body.channel, body.automatic)

    @app.post("/api/updates/install", dependencies=protected)
    def install_update(body: UpdateInstall):
        return updater.install(body.version, body.sha256)

    @app.get("/api/updates/rollback", dependencies=protected)
    def available_rollback():
        return {"installers": [{"version": item["version"], "sha256": item["sha256"]} for item in updater.rollback_options()]}

    @app.post("/api/updates/rollback", dependencies=protected)
    def rollback_update(body: UpdateInstall):
        return updater.rollback(body.version, body.sha256)

    @app.post("/api/archive/export", dependencies=protected)
    def full_archive(body: ArchiveExport):
        return Response(export_archive(workspace, body.scopes, body.password), media_type="application/octet-stream",
                        headers={"Content-Disposition": "attachment; filename=CareerWorkspace.cwarchive"})

    @app.post("/api/archive/preview", dependencies=protected)
    def full_archive_preview(body: ArchiveImport):
        try:
            manifest, _ = read_archive(base64.b64decode(body.archive, validate=True), body.password)
        except ValueError as exc:
            raise WorkspaceError("The archive transfer is invalid.") from exc
        return archive_summary(manifest)

    @app.post("/api/archive/restore", dependencies=protected)
    def full_archive_restore(body: ArchiveImport):
        manifest, files = read_archive(base64.b64decode(body.archive, validate=True), body.password)
        result = restore_archive(workspace, manifest, files, body.scopes, body.expected_revision)
        monitor.preferences_changed()
        return result

    @app.get("/api/sync", dependencies=protected)
    def sync_status():
        return {"configuration": folder_sync.configuration(), "last": workspace.setting("folder_sync_status", None)}

    @app.put("/api/sync", dependencies=protected)
    def configure_sync(body: SyncConfig):
        return folder_sync.configure(body.folder, body.enabled, body.share_profile, body.share_preferences)

    @app.post("/api/sync", dependencies=protected)
    def run_sync():
        return folder_sync.sync()

    @app.post("/api/sync/adopt", dependencies=protected)
    def adopt_sync(body: SyncAdopt):
        result = folder_sync.adopt(body.device, body.scopes, body.expected_revision)
        monitor.preferences_changed()
        return result

    @app.get("/api/mail", dependencies=protected)
    def mail_status():
        return {"providers": mail.status(), "last": workspace.setting("mail_last_result", None)}

    @app.post("/api/mail/connect", dependencies=protected)
    def mail_connect(body: MailConnect):
        return mail.connect(body.provider, body.client_id, body.client_secret)

    @app.get("/api/mail/oauth/callback")
    def mail_callback(request: Request, state: str = "", code: str = ""):
        mail.callback(state, code, request.headers.get("host", ""))
        return Response("Email connected. Return to Career Workspace, then choose Search alerts.", media_type="text/plain")

    @app.delete("/api/mail/{provider}", dependencies=protected)
    def mail_disconnect(provider: str):
        return mail.disconnect(provider)

    @app.post("/api/mail/{provider}/search", dependencies=protected)
    def mail_search(provider: str):
        return mail.search(provider)

    @app.post("/api/mail/eml", dependencies=protected)
    async def import_mail(request: Request):
        return mail.ingest(parse_eml(await request.body()))

    @app.post("/api/companion/pair", dependencies=protected)
    def pair_companion():
        return companion.issue()

    @app.post("/api/companion/revoke", dependencies=protected)
    def revoke_companion():
        return companion.revoke()

    @app.post("/api/companion/extension/pair")
    def exchange_companion(body: CompanionExchange, request: Request):
        supplied_origin = request.headers.get("origin")
        if supplied_origin and supplied_origin != "chrome-extension://" + body.extension:
            raise HTTPException(403, "Invalid extension origin.")
        return companion.exchange(body.code, body.extension)

    @app.post("/api/companion/extension/capture")
    def capture_companion(body: CompanionCapture, request: Request):
        extension = request.headers.get("x-extension-id", "")
        supplied_origin = request.headers.get("origin")
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        if (supplied_origin and supplied_origin != "chrome-extension://" + extension) or not companion.allowed(token, extension):
            raise HTTPException(401, "Pair the companion before capturing a posting.")
        return companion.capture(body, body.applied)

    return app
