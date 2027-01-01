"""Optional model installation, selection, calibration and local writing service."""
from __future__ import annotations

from concurrent.futures import CancelledError
from contextlib import contextmanager
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
import threading
import time
from typing import Literal
from uuid import uuid4

from pydantic import Field

from career_core.profile import LocalModel
from career_core.workspace import RevisionConflict, Workspace, WorkspaceError
from .draft_store import local_directory
from .hardware import inspect_hardware
from .model_catalog import catalog, hardware_key, recommend_models, runtime_options
from .model_downloads import DownloadError, download_asset, verified_file
from .model_runtime import InferenceMetrics, LocalRuntime, RuntimeErrorLocal, install_runtime, runtime_installed, verified_runtime
from .model_writer import CALIBRATION_CASES, calibration_messages, grade_calibration, output_schema, resume_messages, validated_proposals
from .user_endpoint import UserEndpoint


class ModelSelection(LocalModel):
    model_id: str = Field(default="none", pattern=r"^[a-z0-9-]+$", max_length=80)
    backend: Literal["cpu", "vulkan", "metal", "endpoint"] = "cpu"


@dataclass
class ModelTask:
    id: str
    model_id: str
    backend: str
    operation: str
    status: str = "running"
    stage: str = "Preparing"
    transferred: int = 0
    total: int = 0
    error: str = ""
    result: dict | None = None
    cancelled: threading.Event = field(default_factory=threading.Event)

    def public(self):
        return {key: getattr(self, key) for key in ("id", "model_id", "backend", "operation", "status", "stage",
                                                    "transferred", "total", "error", "result")}


class ModelManager:
    def __init__(self, workspace: Workspace):
        self.workspace = workspace
        self.root = workspace.root
        self.catalog = catalog()
        self.models = {item["id"]: item for item in self.catalog["models"]}
        self.assets = {item["id"]: item for item in self.catalog["runtimes"]}
        self.lock = threading.RLock()
        self.inference_lock = threading.Lock()
        self.runtime = LocalRuntime()
        self.endpoint = UserEndpoint(workspace)
        self.task: ModelTask | None = None
        self.thread: threading.Thread | None = None
        self.stopping = threading.Event()
        self.snapshot = None
        self.snapshot_at = 0.0
        self.verified_weights = {}

    def preference(self) -> ModelSelection:
        return ModelSelection.model_validate(self.workspace.setting("model_selection", {}))

    def model_id(self) -> str:
        selected = self.preference()
        if selected.backend == "endpoint":
            config = self.endpoint.status()
            if config:
                return "endpoint:" + sha256((config["url"] + "\n" + config["model"]).encode()).hexdigest()[:20]
        return f"{selected.model_id}:{selected.backend}" if selected.model_id != "none" else "none"

    def _directory(self, group: str, identity: str) -> Path:
        return local_directory(self.root, "models", group, identity)

    def _model(self, identity: str) -> dict:
        if identity not in self.models:
            raise WorkspaceError("Choose a model from the local catalog.")
        return self.models[identity]

    def _model_path(self, model: dict) -> Path:
        return self.root / "models" / "weights" / model["id"] / model["filename"]

    def _runtime_path(self, asset: dict) -> Path:
        return self.root / "models" / "runtimes" / asset["id"]

    def _installed(self):
        models = []
        for item in self.models.values():
            path = self._model_path(item)
            try:
                if path.is_file() and not path.is_symlink() and path.stat().st_size == item["bytes"]:
                    models.append(item["id"])
            except OSError:
                continue
        runtimes = [item["id"] for item in self.assets.values() if runtime_installed(self._runtime_path(item), item)]
        return models, runtimes

    def hardware(self, force=False):
        with self.lock:
            if force or self.snapshot is None or time.monotonic() - self.snapshot_at > 20:
                self.snapshot = inspect_hardware(self.root)
                self.snapshot_at = time.monotonic()
            return self.snapshot

    def _measurements(self, snapshot):
        return self.workspace.setting("model_calibrations", {}).get(hardware_key(snapshot), {})

    def status(self, force=False):
        snapshot = self.hardware(force)
        installed, runtimes = self._installed()
        data = recommend_models(snapshot, source=self.catalog, installed=installed, installed_runtimes=runtimes,
                                measurements=self._measurements(snapshot))
        for model in data["models"]:
            partial = self._model_path(model).with_name(model["filename"] + ".part")
            try:
                model["partial_bytes"] = partial.stat().st_size if partial.is_file() and not partial.is_symlink() else 0
            except OSError:
                model["partial_bytes"] = 0
            for option in model["options"]:
                option["installed"] = model["installed"] and option["runtime_id"] in runtimes
        with self.lock:
            task = self.task.public() if self.task else None
        return data | {"hardware": snapshot, "selection": self.preference().model_dump(), "task": task,
                       "endpoint": self.endpoint.status(),
                       "runtime_loaded": bool(self.runtime.identity), "installed_runtimes": runtimes}

    def _option(self, selection, *, force=False):
        snapshot = self.hardware(force)
        installed, runtimes = self._installed()
        result = recommend_models(snapshot, source=self.catalog, installed=installed, installed_runtimes=runtimes)
        model = next((item for item in result["models"] if item["id"] == selection.model_id), None)
        if model is None:
            raise WorkspaceError("Choose a model from the local catalog.")
        option = next((item for item in model["options"] if item["backend"] == selection.backend), None)
        if option is None:
            raise WorkspaceError("This writing runtime is not supported on the detected computer.")
        return model, option, snapshot

    def select(self, selection: ModelSelection):
        if selection.backend == "endpoint":
            if selection.model_id != "user-endpoint" or not self.endpoint.status():
                raise WorkspaceError("Test the user-owned endpoint before selecting it.")
        elif selection.model_id != "none":
            model, option, _ = self._option(selection)
            if not model["installed"] or not runtime_installed(self._runtime_path(self.assets[option["runtime_id"]]), self.assets[option["runtime_id"]]):
                raise WorkspaceError("Download and verify the model and its runtime before selecting it.")
        self.workspace.save_setting("model_selection", selection.model_dump())
        if self.inference_lock.acquire(blocking=False):
            try:
                self.runtime.close()
            finally:
                self.inference_lock.release()
        return selection

    def configure_endpoint(self, body):
        with self.lock:
            if self.task and self.task.status == "running":
                raise RevisionConflict("Finish the current model operation before changing its endpoint.")
        if not self.inference_lock.acquire(blocking=False):
            raise RevisionConflict("Finish the current writing task before changing its endpoint.")
        try:
            try:
                result = self.endpoint.configure(body)
            except RuntimeErrorLocal as exc:
                raise WorkspaceError(str(exc)) from exc
            self.runtime.close()
            self.workspace.save_setting("model_selection", ModelSelection(model_id="user-endpoint", backend="endpoint").model_dump())
            return result
        finally:
            self.inference_lock.release()

    def disconnect_endpoint(self):
        with self.lock:
            if self.task and self.task.status == "running":
                raise RevisionConflict("Finish the current model operation before disconnecting its endpoint.")
        if not self.inference_lock.acquire(blocking=False):
            raise RevisionConflict("Finish the current writing task before disconnecting its endpoint.")
        try:
            result = self.endpoint.disconnect()
            if self.preference().backend == "endpoint":
                self.workspace.save_setting("model_selection", ModelSelection().model_dump())
            return result
        finally:
            self.inference_lock.release()

    def _launch(self, selection: ModelSelection, operation: str, action):
        self._model(selection.model_id)
        with self.lock:
            if self.stopping.is_set() or self.task and self.task.status == "running":
                raise RevisionConflict("Finish or cancel the current model operation first.")
            task = ModelTask(uuid4().hex, selection.model_id, selection.backend, operation)
            self.task = task

            def run():
                try:
                    action(task)
                    with self.lock:
                        task.status, task.stage = "completed", "Ready" if operation == "install" else "Calibration complete"
                except CancelledError:
                    with self.lock:
                        task.status, task.stage = "cancelled", "Cancelled; you can retry this operation."
                except (WorkspaceError, DownloadError, RuntimeErrorLocal, OSError, ValueError) as exc:
                    with self.lock:
                        task.status, task.stage = "failed", "Operation stopped"
                        task.error = str(exc) if isinstance(exc, (WorkspaceError, DownloadError, RuntimeErrorLocal)) else "The local model operation could not finish. Retry in Settings."
                except Exception:
                    with self.lock:
                        task.status, task.stage = "failed", "Operation stopped"
                        task.error = "The local model operation could not finish. Retry in Settings."

            self.thread = threading.Thread(target=run, name="model-operation", daemon=True)
            self.thread.start()
            return task.public()

    def cancel(self, identity: str):
        with self.lock:
            if not self.task or self.task.id != identity:
                raise WorkspaceError("The model operation could not be found.")
            self.task.cancelled.set()
            return self.task.public()

    def _cancelled(self, task: ModelTask):
        return task.cancelled.is_set() or self.stopping.is_set()

    def install(self, selection: ModelSelection):
        model, option, snapshot = self._option(selection, force=True)
        if not option["capacity"]:
            raise WorkspaceError(option["reason"])
        if snapshot["free_disk_gib"] < option["disk_required_gib"] + 2:
            raise WorkspaceError("Free additional disk space before downloading this local model.")

        def action(task):
            asset = self.assets[option["runtime_id"]]
            assets = [asset]
            if selection.backend == "vulkan":
                fallback = runtime_options(snapshot, self.catalog["runtimes"]).get("cpu")
                if fallback and fallback["id"] != asset["id"]:
                    assets.append(fallback)
            items = [(runtime, "runtimes") for runtime in assets] + [(model, "weights")]
            task.total = sum(item["bytes"] for item, _ in items)
            complete = 0
            for item, group in items:
                if self._cancelled(task):
                    raise CancelledError()
                directory = self._directory(group, item["id"])
                with self.lock:
                    task.stage = "Downloading and checking the inference runtime" if group == "runtimes" else "Downloading and verifying model weights"

                def progress(current, _total):
                    with self.lock:
                        task.transferred = complete + current

                if group == "runtimes":
                    install_runtime(directory, item, cancelled=lambda: self._cancelled(task), progress=progress)
                else:
                    download_asset(item, directory, cancelled=lambda: self._cancelled(task), progress=progress)
                complete += item["bytes"]
            if self._cancelled(task):
                raise CancelledError()
            self.select(selection)
            task.result = selection.model_dump()

        return self._launch(selection, "install", action)

    def remove(self, identity: str):
        model = self._model(identity)
        with self.lock:
            if self.task and self.task.status == "running":
                raise RevisionConflict("Finish or cancel the current model operation first.")
        if not self.inference_lock.acquire(blocking=False):
            raise RevisionConflict("Wait for the current resume or model calibration to finish.")
        try:
            if self.preference().model_id == identity:
                self.workspace.save_setting("model_selection", ModelSelection().model_dump())
            self.runtime.close()
            path = self._model_path(model)
            if path.parent.exists():
                directory = self._directory("weights", identity)
                for name in (model["filename"], model["filename"] + ".part"):
                    candidate = directory / name
                    if candidate.is_file() or candidate.is_symlink():
                        candidate.unlink()
            self.verified_weights.pop(identity, None)
        finally:
            self.inference_lock.release()
        return {"removed": identity}

    def unload(self):
        if not self.inference_lock.acquire(blocking=False):
            raise RevisionConflict("The local model is currently writing or calibrating.")
        try:
            self.runtime.close()
        finally:
            self.inference_lock.release()
        return {"unloaded": True}

    @contextmanager
    def _inference(self, cancelled, automatic=False):
        deadline = time.monotonic() + (1 if automatic else 60)
        while not self.inference_lock.acquire(timeout=.2):
            if cancelled() or self.stopping.is_set():
                raise CancelledError()
            if time.monotonic() > deadline:
                raise RuntimeErrorLocal("The local inference runtime is currently busy.")
        try:
            if cancelled() or self.stopping.is_set():
                raise CancelledError()
            yield
        finally:
            self.runtime.keep_until_idle()
            self.inference_lock.release()

    def _weights(self, model, cancelled):
        path = self._model_path(model)
        if not path.is_file() or path.is_symlink():
            raise RuntimeErrorLocal("Download the selected local model in Settings first.")
        safe_directory = self._directory("weights", model["id"])
        if path.parent != safe_directory:
            raise RuntimeErrorLocal("The selected model location is invalid.")
        stat = path.stat()
        stamp = (stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
        if self.verified_weights.get(model["id"]) != stamp:
            if not verified_file(path, model, cancelled):
                raise RuntimeErrorLocal("The model file changed or failed its integrity check. Download it again in Settings.")
            self.verified_weights[model["id"]] = stamp
        return path

    def _run(self, selection, messages, cancelled, progress, *, max_tokens=850, allow_fallback=True, automatic=False, schema=None):
        if selection.backend == "endpoint":
            if automatic:
                raise RuntimeErrorLocal("Automatic drafts use local offline writing when an external endpoint is selected.")
            with self._inference(cancelled, automatic):
                combined = lambda: cancelled() or self.stopping.is_set()
                progress("Writing with your configured endpoint", .4)
                return self.endpoint.run(messages, max_tokens=max_tokens, cancelled=combined,
                                         progress=lambda count: progress("Writing with your configured endpoint", min(.69, .4 + count / max_tokens * .29)))
        model = self._model(selection.model_id)
        with self._inference(cancelled, automatic):
            combined = lambda: cancelled() or self.stopping.is_set()
            weights = self._weights(model, combined)
            backends = [selection.backend]
            if allow_fallback and selection.backend != "cpu":
                backends.append("cpu")
            error = None
            for backend in backends:
                if combined():
                    raise CancelledError()
                # Release a previous model before evaluating available RAM.
                if self.runtime.identity and (self.runtime.identity[1] != str(weights) or self.runtime.identity[2] != backend):
                    self.runtime.close()
                writing_started = False
                try:
                    setting = ModelSelection(model_id=selection.model_id, backend=backend)
                    _, option, snapshot = self._option(setting, force=True)
                    warm = bool(self.runtime.identity)
                    if not option["available_now"] and not warm:
                        raise RuntimeErrorLocal(option["reason"])
                    asset = self.assets[option["runtime_id"]]
                    directory = self._directory("runtimes", asset["id"])
                    progress("Checking the installed local runtime", .30)
                    executable = verified_runtime(directory, asset, combined)
                    metrics = InferenceMetrics.begin(option["gpu_name"] if backend == "vulkan" else None)
                    threads = max(1, min(8, snapshot["physical_cpu_cores"] - 1 if automatic else snapshot["physical_cpu_cores"]))
                    progress("Loading the local writing model", .34)
                    self.runtime.ensure(executable, weights, backend=backend, gpu_name=option["gpu_name"],
                                        context=model["context_tokens"], threads=threads, cancelled=combined, metrics=metrics)
                    progress("Writing locally", .40)
                    writing_started = True
                    def tokens(count):
                        if count % 20 == 0:
                            progress("Writing locally", min(.69, .40 + count / max_tokens * .29))
                    result, measures = self.runtime.generate(messages, max_tokens=max_tokens, qwen=model["family"] == "Qwen",
                                                            cancelled=combined, progress=tokens, metrics=metrics, schema=schema)
                    measures["backend"] = backend
                    return result, measures
                except (DownloadError, RuntimeErrorLocal, WorkspaceError, OSError) as exc:
                    error = exc
                    self.runtime.close()
                    if writing_started:
                        break
            raise RuntimeErrorLocal(str(error) if error else "The local writing model is unavailable.")

    def writer_provider(self, automatic=False, progress=lambda message, fraction: None):
        selection = self.preference()
        if selection.model_id == "none" or (automatic and selection.backend == "endpoint"):
            return None

        def writer(draft, evidence, matches, cancelled):
            data, measures = self._run(selection, resume_messages(draft, evidence, matches), cancelled, progress,
                                       max_tokens=650, automatic=automatic, schema=output_schema(draft.mode))
            proposals = validated_proposals(data, evidence, matches, draft.mode)
            return proposals, "User-owned endpoint" if selection.backend == "endpoint" else f"{selection.model_id}:{measures['backend']}"

        return writer

    def calibrate(self, selection: ModelSelection):
        model, option, snapshot = self._option(selection, force=True)
        if not model["installed"] or not runtime_installed(self._runtime_path(self.assets[option["runtime_id"]]), self.assets[option["runtime_id"]]):
            raise WorkspaceError("Install this model and runtime before calibrating.")

        def action(task):
            results = []
            task.total = len(CALIBRATION_CASES)
            for case in CALIBRATION_CASES:
                def progress(stage, _fraction):
                    with self.lock:
                        task.stage = f"{case['name']} · {stage}"
                data, metrics = self._run(selection, calibration_messages(case), lambda: self._cancelled(task),
                                          progress, max_tokens=300, allow_fallback=False, schema=output_schema("calibration"))
                results.append(metrics | grade_calibration(case, data) | {"name": case["name"]})
                with self.lock:
                    task.transferred = len(results)
            speeds = [item["tokens_per_second"] for item in results if item["tokens_per_second"]]
            gpu_growth = [item["gpu_memory_growth_gib"] for item in results if item.get("gpu_memory_growth_gib") is not None]
            summary = {"cases": results, "passed_evidence": sum(item["evidence_passed"] for item in results),
                       "passed_examples": sum(item["example_passed"] for item in results),
                       "tokens_per_second": round(sum(speeds) / len(speeds), 2) if speeds else None,
                       "peak_rss_gib": max(item["peak_rss_gib"] for item in results),
                       "gpu_memory_growth_gib": max(gpu_growth) if gpu_growth else None,
                       "swap_growth_gib": max(item["swap_growth_gib"] for item in results)}
            with self.lock:
                saved = self.workspace.setting("model_calibrations", {})
                saved.setdefault(hardware_key(snapshot), {})[f"{selection.model_id}:{selection.backend}"] = summary
                self.workspace.save_setting("model_calibrations", saved)
                task.result = summary
            try:
                self.unload()
            except RevisionConflict:
                pass

        return self._launch(selection, "calibrate", action)

    def close(self):
        self.stopping.set()
        with self.lock:
            if self.task:
                self.task.cancelled.set()
        self.runtime.close()
        if self.thread:
            self.thread.join(timeout=5)
