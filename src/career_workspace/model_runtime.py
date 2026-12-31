"""A single local llama.cpp server with bounded and cancellable inference."""
from __future__ import annotations

from concurrent.futures import CancelledError
from contextlib import suppress
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import threading
import time

import httpx
import psutil

from .hardware import GIB, _nvidia_gpus
from .model_downloads import DownloadError, digest_file, download_asset, extract_runtime, verified_file


class RuntimeErrorLocal(RuntimeError):
    pass


def _executable(package: Path) -> Path:
    filename = "llama-server.exe" if os.name == "nt" else "llama-server"
    matches = [path for path in package.rglob(filename) if path.is_file() and path.resolve().is_relative_to(package.resolve())]
    if len(matches) != 1:
        raise DownloadError("The verified archive does not contain the expected inference executable.")
    return matches[0]


def _manifest(package: Path, cancelled=lambda: False) -> dict:
    return {path.relative_to(package).as_posix(): digest_file(path, cancelled)
            for path in sorted(package.rglob("*")) if path.is_file()}


def runtime_installed(directory: Path, asset: dict) -> bool:
    try:
        record = json.loads((directory / "runtime.json").read_text(encoding="utf-8"))
        archive = directory / asset["filename"]
        package = directory / "package"
        return (record["archive_sha256"] == asset["sha256"] and archive.is_file()
                and archive.stat().st_size == asset["bytes"] and not package.is_symlink()
                and not package.is_junction() and _executable(package).is_file())
    except (OSError, ValueError, KeyError, DownloadError):
        return False


def verified_runtime(directory: Path, asset: dict, cancelled=lambda: False) -> Path:
    if not runtime_installed(directory, asset) or not verified_file(directory / asset["filename"], asset, cancelled):
        raise DownloadError("The local inference runtime is missing or damaged. Reinstall it in Settings.")
    package = directory / "package"
    record = json.loads((directory / "runtime.json").read_text(encoding="utf-8"))
    if any(not path.resolve().is_relative_to(package.resolve()) for path in package.rglob("*")):
        raise DownloadError("The local runtime contains an unexpected link.")
    if _manifest(package, cancelled) != record["files"]:
        raise DownloadError("The local inference runtime changed after installation. Reinstall it in Settings.")
    return _executable(package)


def install_runtime(directory: Path, asset: dict, *, cancelled=lambda: False, progress=lambda n, total: None) -> Path:
    archive = download_asset(asset, directory, cancelled=cancelled, progress=progress)
    if runtime_installed(directory, asset):
        try:
            return verified_runtime(directory, asset, cancelled)
        except DownloadError:
            pass
    with tempfile.TemporaryDirectory(prefix=".runtime-", dir=directory) as staged:
        package = Path(staged) / "package"
        extract_runtime(archive, package, cancelled)
        _executable(package)
        files = _manifest(package, cancelled)
        if cancelled():
            raise CancelledError()
        existing = directory / "package"
        if existing.exists():
            if existing.is_symlink() or existing.is_junction() or not existing.resolve().is_relative_to(directory.resolve()):
                raise DownloadError("Choose a safe location for the local runtime.")
            shutil.rmtree(existing)
        package.replace(existing)
        manifest = Path(staged) / "runtime.json"
        manifest.write_text(json.dumps({"archive_sha256": asset["sha256"], "files": files}), encoding="utf-8")
        manifest.replace(directory / "runtime.json")
    return _executable(directory / "package")


@dataclass
class InferenceMetrics:
    started: float
    baseline_swap: int
    baseline_memory: int
    peak_rss: int = 0
    peak_memory_delta: int = 0
    peak_swap_delta: int = 0
    first_token: float | None = None
    output_tokens: int | None = None
    startup_seconds: float = 0
    gpu_name: str | None = None
    gpu_baseline_free: float | None = None
    peak_gpu_growth: float | None = None
    last_gpu_sample: float = 0

    @classmethod
    def begin(cls, gpu_name=None):
        metrics = cls(time.monotonic(), psutil.swap_memory().used, psutil.virtual_memory().available)
        metrics.gpu_name = gpu_name
        if gpu_name:
            metrics.gpu_baseline_free = metrics._gpu_free()
        return metrics

    def _gpu_free(self):
        return next((gpu["available_gib"] for gpu in _nvidia_gpus() if gpu["name"] == self.gpu_name), None)

    def sample(self, pid: int):
        with suppress(psutil.Error, OSError):
            rss = psutil.Process(pid).memory_info().rss
            self.peak_rss = max(self.peak_rss, rss)
        self.peak_memory_delta = max(self.peak_memory_delta, self.baseline_memory - psutil.virtual_memory().available)
        self.peak_swap_delta = max(self.peak_swap_delta, psutil.swap_memory().used - self.baseline_swap)
        if self.gpu_baseline_free is not None and time.monotonic() - self.last_gpu_sample >= 1.0:
            self.last_gpu_sample = time.monotonic()
            free = self._gpu_free()
            if free is not None:
                self.peak_gpu_growth = max(self.peak_gpu_growth or 0, self.gpu_baseline_free - free)

    def result(self, elapsed: float) -> dict:
        generation = elapsed - self.first_token if self.first_token is not None else 0
        speed = self.output_tokens / generation if self.output_tokens and generation > .05 else None
        return {"first_token_seconds": round(self.first_token, 2) if self.first_token is not None else None,
                "startup_seconds": round(self.startup_seconds, 2), "elapsed_seconds": round(elapsed, 2),
                "output_tokens": self.output_tokens, "tokens_per_second": round(speed, 2) if speed else None,
                "peak_rss_gib": round(self.peak_rss / GIB, 3), "system_memory_growth_gib": round(self.peak_memory_delta / GIB, 3),
                "swap_growth_gib": round(self.peak_swap_delta / GIB, 3),
                "gpu_memory_growth_gib": round(self.peak_gpu_growth, 3) if self.peak_gpu_growth is not None else None}


def _gpu_device(executable: Path, name: str) -> str:
    try:
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        result = subprocess.run([str(executable), "--list-devices"], cwd=executable.parent, capture_output=True,
                                text=True, encoding="utf-8", errors="replace", timeout=8, creationflags=flags)
        for line in (result.stdout + "\n" + result.stderr).splitlines():
            match = re.search(r"\b(Vulkan\d+)\s*:\s*(.+)", line, re.I)
            if match and (name.casefold() in match[2].casefold() or match[2].split(" (")[0].casefold() in name.casefold()):
                return match[1]
    except (OSError, subprocess.SubprocessError):
        pass
    raise RuntimeErrorLocal("The selected GPU could not be opened by the installed Vulkan runtime.")


def structured_output(text: str) -> dict:
    try:
        result = json.loads(text)
        if isinstance(result, dict):
            return result
    except ValueError:
        pass
    # A bounded response may end during the last item. Retain completed JSON
    # objects only; the writer independently validates their evidence and IDs.
    recovered = {}
    decoder = json.JSONDecoder()
    for key in ("rewrites", "examples"):
        match = re.search(rf'"{key}"\s*:\s*\[', text)
        if not match:
            continue
        offset = match.end()
        items = []
        while offset < len(text):
            offset += len(text[offset:]) - len(text[offset:].lstrip(" ,\n\r\t"))
            if offset >= len(text) or text[offset] != "{":
                break
            try:
                item, offset = decoder.raw_decode(text, offset)
            except ValueError:
                break
            if isinstance(item, dict):
                items.append(item)
        if items:
            recovered[key] = items
    if recovered:
        return recovered
    raise ValueError("The model did not produce a complete JSON item.")


class LocalRuntime:
    def __init__(self):
        self.process: subprocess.Popen | None = None
        self.client: httpx.Client | None = None
        self.identity = None
        self.alias = ""
        self.lock = threading.RLock()
        self.idle_timer = None

    def close(self):
        with self.lock:
            if self.idle_timer:
                self.idle_timer.cancel()
                self.idle_timer = None
            process, self.process = self.process, None
            client, self.client = self.client, None
            self.identity = None
        if process is not None and process.poll() is None:
            with suppress(OSError):
                process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                with suppress(OSError):
                    process.kill()
                with suppress(subprocess.TimeoutExpired, OSError):
                    process.wait(timeout=2)
        if client:
            client.close()

    def keep_until_idle(self, seconds=90):
        with self.lock:
            if self.idle_timer:
                self.idle_timer.cancel()
            self.idle_timer = threading.Timer(seconds, self.close)
            self.idle_timer.daemon = True
            self.idle_timer.start()

    def ensure(self, executable: Path, weights: Path, *, backend: str, gpu_name: str | None, context: int,
               threads: int, cancelled, metrics: InferenceMetrics):
        identity = (str(executable), str(weights), backend)
        with self.lock:
            if self.idle_timer:
                self.idle_timer.cancel()
                self.idle_timer = None
            current = self.process
            if self.identity == identity and current is not None and current.poll() is None:
                return
        self.close()
        if cancelled():
            raise CancelledError()
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        token, alias = secrets.token_urlsafe(32), "local-" + secrets.token_hex(12)
        argv = [str(executable), "--model", str(weights), "--host", "127.0.0.1", "--port", str(port),
                "--api-key", token, "--alias", alias, "--ctx-size", str(context), "--parallel", "1",
                "--threads", str(threads), "--threads-batch", str(threads), "--n-gpu-layers", "0" if backend == "cpu" else "all",
                "--no-webui"]
        if backend == "vulkan":
            argv += ["--device", _gpu_device(executable, gpu_name or "")]
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith(("LLAMA_ARG_", "GGML_"))}
        env["HF_HUB_OFFLINE"] = "1"
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        started = time.monotonic()
        try:
            process = subprocess.Popen(argv, cwd=executable.parent, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, env=env, creationflags=flags)
        except OSError as exc:
            raise RuntimeErrorLocal("The verified local runtime could not be started.") from exc
        client = httpx.Client(base_url=f"http://127.0.0.1:{port}", headers={"Authorization": "Bearer " + token},
                              timeout=httpx.Timeout(60, connect=2), trust_env=False)
        with self.lock:
            self.process, self.client, self.alias, self.identity = process, client, alias, identity
        try:
            deadline = started + 75
            while time.monotonic() < deadline:
                if cancelled():
                    raise CancelledError()
                if process.poll() is not None:
                    raise RuntimeErrorLocal("The local runtime exited while loading the model.")
                metrics.sample(process.pid)
                if psutil.virtual_memory().available < GIB:
                    raise RuntimeErrorLocal("Available memory became too low to load the model.")
                try:
                    response = client.get("/health", timeout=2)
                    if response.status_code == 200:
                        models = client.get("/v1/models", timeout=2)
                        if models.status_code == 200 and any(item.get("id") == alias for item in models.json().get("data", [])):
                            metrics.startup_seconds = time.monotonic() - started
                            return
                except (httpx.HTTPError, ValueError, AttributeError):
                    pass
                time.sleep(.25)
            raise RuntimeErrorLocal("The local model did not become ready within 75 seconds.")
        except BaseException:
            self.close()
            raise

    def generate(self, messages, *, max_tokens=850, temperature=.15, qwen=False, cancelled=lambda: False,
                 progress=lambda n: None, metrics: InferenceMetrics | None = None, deadline_seconds=150, schema=None) -> tuple[dict, dict]:
        with self.lock:
            client, process, alias = self.client, self.process, self.alias
        if client is None or process is None or process.poll() is not None:
            raise RuntimeErrorLocal("The local writing runtime is unavailable.")
        metrics = metrics or InferenceMetrics.begin()
        started = time.monotonic()
        done = threading.Event()
        stopped = []

        def watch():
            while not done.wait(.25):
                metrics.sample(process.pid)
                if cancelled():
                    stopped.append(CancelledError())
                elif time.monotonic() - started > deadline_seconds:
                    stopped.append(RuntimeErrorLocal("The local model reached the generation time budget."))
                elif psutil.virtual_memory().available < GIB:
                    stopped.append(RuntimeErrorLocal("Available memory became too low to complete inference."))
                if stopped:
                    with suppress(OSError):
                        process.terminate()
                    return

        watcher = threading.Thread(target=watch, name="model-resource-watch", daemon=True)
        watcher.start()
        prompt = {"model": alias, "messages": messages, "max_tokens": max_tokens, "temperature": temperature,
                  "stream": True, "stream_options": {"include_usage": True}, "response_format": {"type": "json_object"}}
        if schema:
            prompt["response_format"] = {"type": "json_schema", "json_schema": {"name": "resume_proposals", "strict": True, "schema": schema}}
        if qwen:
            prompt["chat_template_kwargs"] = {"enable_thinking": False}
        parts = []
        try:
            with client.stream("POST", "/v1/chat/completions", json=prompt) as response:
                if response.status_code != 200:
                    raise RuntimeErrorLocal(f"The local writing runtime returned HTTP {response.status_code}.")
                for line in response.iter_lines():
                    if stopped:
                        raise stopped[0]
                    if not line.startswith("data:"):
                        continue
                    content = line[5:].strip()
                    if content == "[DONE]":
                        break
                    event = json.loads(content)
                    for choice in event.get("choices") or []:
                        delta = choice.get("delta") or {}
                        text = delta.get("content")
                        if text:
                            if metrics.first_token is None:
                                metrics.first_token = time.monotonic() - started
                            parts.append(text)
                            progress(len(parts))
                    count = (event.get("usage") or {}).get("completion_tokens")
                    if count is not None:
                        metrics.output_tokens = count
            if cancelled():
                raise CancelledError()
            if stopped:
                raise stopped[0]
            result = structured_output("".join(parts))
            metrics.sample(process.pid)
            return result, metrics.result(time.monotonic() - started)
        except (httpx.HTTPError, ValueError) as exc:
            if stopped:
                raise stopped[0] from exc
            if cancelled():
                raise CancelledError() from exc
            raise RuntimeErrorLocal("The local model did not return a complete structured response.") from exc
        finally:
            done.set()
            watcher.join(timeout=1)
            metrics.sample(process.pid)
            if stopped or cancelled():
                self.close()
