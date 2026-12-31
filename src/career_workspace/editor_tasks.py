"""One cancellable local resume worker shared by manual and automatic drafts."""
from __future__ import annotations

from collections import deque
from concurrent.futures import CancelledError
from dataclasses import dataclass, field
from io import BytesIO
import logging
from pathlib import Path
import threading

import psutil
import pypdfium2 as pdfium

from career_core.workspace import RevisionConflict, WorkspaceError
from resume_engine.editor_layout import LayoutOverflow, plan_layout, render_layout
from resume_engine.editor_models import DraftRequest, PreviewResult, ResumeTarget, new_id
from .draft_store import DraftStore, file_digest
from .editor_engine import build_content


_LOGGER = logging.getLogger(__name__)
_ACTIVE = {"queued", "running"}


@dataclass
class ResumeTask:
    id: str
    draft_id: str
    revision: int
    operation: str
    automatic: bool = False
    status: str = "queued"
    stage: str = "Waiting for the resume worker"
    progress: float = 0.0
    error: str = ""
    cancelled: threading.Event = field(default_factory=threading.Event)

    def public(self) -> dict:
        return {"id": self.id, "draft_id": self.draft_id, "revision": self.revision,
                "operation": self.operation, "automatic": self.automatic, "status": self.status,
                "stage": self.stage, "progress": self.progress, "error": self.error}


class ResumeWorker:
    def __init__(self, store: DraftStore, *, writer_provider=None, model_id=lambda: "none"):
        self.store = store
        self.writer_provider = writer_provider
        self.model_id = model_id
        self.condition = threading.Condition()
        self.tasks: dict[str, ResumeTask] = {}
        self.pending: deque[str] = deque()
        self.stopping = False
        self.auto_requested = False
        self.thread: threading.Thread | None = None

    def start(self):
        with self.condition:
            if self.thread and self.thread.is_alive():
                return
            self.stopping = False
            self.thread = threading.Thread(target=self._loop, name="resume-worker", daemon=True)
            self.thread.start()
        if self.store.settings().auto_enabled:
            self.schedule_auto()

    def close(self):
        with self.condition:
            self.stopping = True
            for task in self.tasks.values():
                if task.status in _ACTIVE:
                    task.cancelled.set()
            self.condition.notify_all()
        if self.thread:
            self.thread.join(timeout=12)

    def schedule_auto(self):
        with self.condition:
            self.auto_requested = True
            self.condition.notify_all()

    def pause_automatic(self):
        with self.condition:
            self.auto_requested = False
            for task in self.tasks.values():
                if task.automatic and task.status in _ACTIVE:
                    task.cancelled.set()
            self.condition.notify_all()

    def submit(self, identifier: str, revision: int, operation: str, *, automatic=False) -> dict:
        if operation not in {"build", "preview"}:
            raise WorkspaceError("Unknown resume operation.")
        draft = self.store.get(identifier)
        if draft.revision != revision:
            raise RevisionConflict("The resume draft changed. Reopen the current draft before continuing.")
        if operation == "preview" and not draft.built:
            raise WorkspaceError("Build the resume draft before refreshing its preview.")
        with self.condition:
            if self.stopping:
                raise WorkspaceError("The resume worker is shutting down.")
            for task in self.tasks.values():
                if task.draft_id == identifier and task.status in _ACTIVE:
                    if task.operation == operation and task.revision == revision:
                        return task.public()
                    raise RevisionConflict("Another operation is already preparing this draft.")
            task = ResumeTask(new_id(), identifier, revision, operation, automatic)
            self.tasks[task.id] = task
            if automatic:
                self.pending.append(task.id)
            else:
                # Manual work goes ahead of queued automatic jobs.
                self.pending.appendleft(task.id)
                for active in self.tasks.values():
                    if active.automatic and active.status == "running":
                        active.cancelled.set()
            self.condition.notify_all()
            return task.public()

    def get(self, identifier: str) -> dict:
        with self.condition:
            if identifier not in self.tasks:
                raise WorkspaceError("This resume operation could not be found.")
            return self.tasks[identifier].public()

    def active(self) -> list[dict]:
        with self.condition:
            return [task.public() for task in self.tasks.values() if task.status in _ACTIVE]

    def cancel(self, identifier: str):
        with self.condition:
            if identifier not in self.tasks:
                raise WorkspaceError("This resume operation could not be found.")
            task = self.tasks[identifier]
            if task.status in _ACTIVE:
                task.cancelled.set()
                if task.status == "queued":
                    task.status, task.stage = "cancelled", "Resume preparation cancelled"
            self.condition.notify_all()

    def _update(self, task: ResumeTask, stage: str, progress: float):
        with self.condition:
            task.stage, task.progress = stage, progress

    @staticmethod
    def _cancel(task: ResumeTask):
        if task.cancelled.is_set():
            raise CancelledError("Resume preparation cancelled.")

    def _can_auto(self, settings) -> bool:
        if not settings.auto_enabled:
            return False
        try:
            battery = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
        except (OSError, NotImplementedError):
            battery = None
        if battery is not None and not battery.power_plugged and not settings.auto_on_battery:
            return False
        if psutil.virtual_memory().available < 2 * 1024 ** 3:
            return False
        return not settings.auto_idle_only or psutil.cpu_percent(interval=0.15) < 25

    def _queue_automatic(self):
        settings = self.store.settings()
        if not settings.auto_enabled:
            return
        if not self._can_auto(settings):
            with self.condition:
                self.auto_requested = True
            return
        state = self.store.workspace.snapshot()
        if not state["profile"].get("name"):
            return
        count = 0
        for job in state["jobs"]:
            if count >= settings.auto_limit or self.stopping:
                break
            fit = job["fit"]
            if job["state"] != "opportunity" or fit["eligibility"] == "excluded" or fit["score"] is None or fit["score"] < settings.auto_threshold:
                continue
            request = DraftRequest(expected_revision=state["revision"], target=ResumeTarget(job_id=job["id"]),
                                   workflow=settings.workflow, mode=settings.mode, page_size=settings.page_size,
                                   page_limit=settings.page_limit)
            try:
                draft = self.store.create(request, self.model_id(), automatic=True)
                if draft.automatic and not draft.built and draft.automatic_attempts < 2:
                    self.submit(draft.id, draft.revision, "build", automatic=True)
                    count += 1
            except (WorkspaceError, ValueError):
                continue

    def _preview(self, draft, task: ResumeTask):
        self._cancel(task)
        self._update(task, "Rendering and checking the PDF preview", 0.85)
        folder = self.store.preview_folder(draft.id)
        staged = folder / f".staged-{task.id}.pdf"
        try:
            try:
                layout = plan_layout(draft)
                checks = render_layout(layout, staged)
                self._cancel(task)
                if not checks["geometry_passed"]:
                    result = PreviewResult(revision=draft.revision, status="error", message="The PDF did not pass its text or geometry checks. Review the highlighted content and try again.", checks=checks)
                else:
                    digest = file_digest(staged)
                    staged.replace(folder / f"Preview-{draft.revision}.pdf")
                    result = PreviewResult(revision=draft.revision, status="ready", sha256=digest,
                                           message="Checked preview ready.", checks=checks)
            except LayoutOverflow as exc:
                result = PreviewResult(revision=draft.revision, status="overflow", message=str(exc))
            except ValueError as exc:
                result = PreviewResult(revision=draft.revision, status="error", message=str(exc))
            self._cancel(task)
            self.store.preview_result(draft.id, draft.revision, result)
            if result.status == "ready":
                for old in folder.glob("Preview-*.pdf"):
                    if old.name != f"Preview-{draft.revision}.pdf" and not old.is_symlink():
                        try:
                            old.unlink(missing_ok=True)
                        except OSError:
                            pass
            return draft.revision, result
        finally:
            staged.unlink(missing_ok=True)

    def _run(self, task: ResumeTask):
        draft = self.store.get(task.draft_id)
        if draft.revision != task.revision:
            raise RevisionConflict("The resume draft changed while waiting for the worker.")
        self._cancel(task)
        if task.operation == "build":
            if task.automatic:
                if not self._can_auto(self.store.settings()):
                    raise CancelledError("Automatic resume preparation deferred due to local resource settings.")
                draft = self.store.auto_attempt(draft.id, draft.revision)
            writer = self.writer_provider(task.automatic, lambda stage, amount: self._update(task, stage, amount)) if self.writer_provider and draft.mode != "verified" else None
            built = build_content(draft, cancelled=task.cancelled.is_set, progress=lambda stage, amount: self._update(task, stage, amount), writer=writer)
            self._cancel(task)
            draft = self.store.finish_build(built, draft.revision)
            with self.condition:
                task.revision = draft.revision
        revision, result = self._preview(draft, task)
        with self.condition:
            task.revision = revision
            task.status = "completed"
            task.stage = result.message
            task.progress = 1.0

    def _loop(self):
        while True:
            with self.condition:
                if self.stopping:
                    return
                if not self.pending and not self.auto_requested:
                    self.condition.wait(timeout=15)
                    continue
                identifier = self.pending.popleft() if self.pending else None
                auto = self.auto_requested and identifier is None
                if auto:
                    self.auto_requested = False
                task = self.tasks.get(identifier) if identifier else None
                if task and task.status == "queued" and not task.cancelled.is_set():
                    task.status, task.stage = "running", "Preparing resume"
                elif task:
                    continue
            if task is None:
                if auto:
                    try:
                        self._queue_automatic()
                    except Exception:
                        _LOGGER.exception("Automatic resume preparation could not be scheduled")
                    if self.auto_requested:
                        with self.condition:
                            self.condition.wait(timeout=20)
                continue
            try:
                self._run(task)
            except CancelledError as exc:
                with self.condition:
                    task.status, task.stage = "cancelled", str(exc) or "Resume preparation cancelled"
            except (WorkspaceError, ValueError) as exc:
                with self.condition:
                    task.status, task.error, task.stage = "failed", str(exc), "Resume preparation stopped"
            except Exception:
                _LOGGER.exception("Resume worker failed")
                with self.condition:
                    task.status, task.error, task.stage = "failed", "The resume worker could not finish this task.", "Resume preparation stopped"
            finally:
                with self.condition:
                    # Keep recent completed operations available to the editor.
                    if len(self.tasks) > 150:
                        for key, value in list(self.tasks.items()):
                            if len(self.tasks) <= 120:
                                break
                            if value.status not in _ACTIVE:
                                self.tasks.pop(key, None)


def preview_image(store: DraftStore, identifier: str, revision: int, page_number: int) -> bytes:
    draft = store.get(identifier)
    if draft.revision != revision:
        raise RevisionConflict("The displayed preview is from an older draft version.")
    path = store.preview_path(draft)
    pdf = pdfium.PdfDocument(path)
    try:
        if not 1 <= page_number <= len(pdf):
            raise WorkspaceError("This preview page could not be found.")
        page = pdf[page_number - 1]
        try:
            bitmap = page.render(scale=1.6)
            try:
                stream = BytesIO()
                bitmap.to_pil().save(stream, format="PNG")
                return stream.getvalue()
            finally:
                bitmap.close()
        finally:
            page.close()
    finally:
        pdf.close()
