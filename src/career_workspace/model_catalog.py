"""Pinned model/runtime metadata and conservative, local resource estimates."""
from __future__ import annotations

from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import re

from .hardware import GIB


@lru_cache
def catalog() -> dict:
    resource = json.loads(Path(__file__).with_name("model_catalog.json").read_text(encoding="utf-8"))
    for group in ("models", "runtimes"):
        entries = resource[group]
        if len({item["id"] for item in entries}) != len(entries):
            raise ValueError("Duplicate model catalog identifier.")
        for item in entries:
            if (not re.fullmatch(r"[a-z0-9-]+", item["id"]) or
                not re.fullmatch(r"[0-9a-f]{64}", item["sha256"]) or item["bytes"] <= 0):
                raise ValueError("Invalid model catalog integrity metadata.")
    return resource


def hardware_key(snapshot: dict) -> str:
    values = {key: snapshot.get(key) for key in ("system", "architecture", "cpu_name", "physical_cpu_cores",
                                                 "total_memory_gib", "unified_memory")}
    values["gpus"] = [(item["name"], item["dedicated_gib"]) for item in snapshot.get("gpus", [])]
    return sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()[:24]


def runtime_options(snapshot: dict, entries=None) -> dict[str, dict]:
    entries = entries if entries is not None else catalog()["runtimes"]
    runtimes = {item["backend"]: item for item in entries
                if item["system"] == snapshot["system"] and item["architecture"] == snapshot["architecture"]}
    if snapshot["architecture"] == "x64" and snapshot.get("avx2") is not True:
        return {}
    if not snapshot.get("gpus"):
        runtimes.pop("vulkan", None)
    if "metal" in runtimes:
        runtimes["cpu"] = runtimes["metal"]
    return runtimes


def _speed_estimate(model: dict, snapshot: dict, backend: str) -> tuple[int, int]:
    # Broad planning ranges for 500 generated tokens. The device-specific
    # benchmark replaces this heuristic when the user calibrates a model.
    size = model["parameters_b"]
    cores = max(1, snapshot["physical_cpu_cores"])
    if backend == "vulkan":
        low, high = max(4, 36 / size), max(12, 160 / size)
    elif backend == "metal":
        low, high = max(3, 18 / size), max(10, 100 / size)
    else:
        low = max(.8, min(cores, 8) * 3 / size)
        high = max(low + 1, min(cores, 12) * 10 / size)
    return max(1, round(500 / high)), max(2, round(500 / low))


def resource_option(model: dict, runtime: dict, backend: str, snapshot: dict, *, installed=False, runtime_exists=False,
                    fallback_exists=False, fallback_runtime=None) -> dict:
    weight = model["bytes"] / GIB
    allowance = 1.25 if model["parameters_b"] < 5 else 1.7
    working = round(weight * 1.14 + allowance, 2)
    reserve = max(2.0, min(3.5, snapshot["total_memory_gib"] * .13))
    total_ram = snapshot["total_memory_gib"] - reserve
    available_ram = snapshot["available_memory_gib"] - reserve
    gpu = None
    vram = None
    if backend == "vulkan":
        gpu = max((item for item in snapshot.get("gpus", []) if item["dedicated_gib"]),
                  key=lambda item: (item["available_gib"] if item["available_gib"] is not None else item["dedicated_gib"] * .65),
                  default=None)
        # Vulkan can retain host mappings and staging buffers even when
        # the weights are offloaded. Reserve a comparable host working set.
        ram = round(max(2.0, weight * 1.05 + (.7 if model["parameters_b"] < 5 else 1.1)), 2)
        vram = working
        gpu_total = gpu["dedicated_gib"] - .75 if gpu else 0
        gpu_available = (gpu["available_gib"] - .75 if gpu and gpu["available_gib"] is not None
                         else (gpu["dedicated_gib"] * .65 - .75 if gpu else 0))
        capacity = ram <= total_ram and vram <= gpu_total
        now = ram <= available_ram and vram <= gpu_available
        spare = min(available_ram - ram, gpu_available - vram)
    else:
        ram = max(working, round(weight * 1.3 + 1.2, 2))
        if model["parameters_b"] >= 8:
            # The 8B CPU holdout reached roughly 9.9 GiB resident memory; reserve
            # for the observed loading/runtime overhead on CPU and unified memory.
            ram = max(ram, round(weight * 1.55 + 2.5, 2))
        capacity = ram <= total_ram
        now = ram <= available_ram
        spare = available_ram - ram
    downloads = 0 if installed else model["bytes"]
    if not runtime_exists:
        downloads += runtime["bytes"]
    if fallback_runtime and fallback_runtime["id"] != runtime["id"] and not fallback_exists:
        downloads += fallback_runtime["bytes"]
    disk_required = downloads / GIB + (0.25 if runtime_exists and (fallback_exists or not fallback_runtime) else .75)
    disk_ok = snapshot["free_disk_gib"] >= disk_required + 2.0
    available = capacity and now and disk_ok
    if not disk_ok:
        reason = "More free disk space is needed, including a 2 GiB reserve."
    elif not capacity:
        reason = "The estimated working set exceeds this computer's safe memory budget."
    elif not now:
        reason = "Current available memory is insufficient; close memory-intensive apps and recheck."
    elif gpu and gpu["available_gib"] is None:
        reason = "Estimated GPU capacity from installed memory; live free GPU memory is unavailable."
    else:
        reason = "Estimated to leave room for the workspace and other applications."
    return {"backend": backend, "runtime_id": runtime["id"], "ram_gib": ram, "vram_gib": vram,
            "gpu_name": gpu["name"] if gpu else None, "download_bytes": downloads,
            "disk_required_gib": round(disk_required, 2), "capacity": capacity, "available_now": available,
            "reason": reason, "spare_gib": round(spare, 1), "estimated_seconds_500_tokens": _speed_estimate(model, snapshot, backend)}


def recommend_models(snapshot: dict, *, source=None, installed=(), installed_runtimes=(), measurements=None) -> dict:
    source = source or catalog()
    measurements = measurements or {}
    runtimes = runtime_options(snapshot, source["runtimes"])
    rows = []
    for model in source["models"]:
        choices = []
        for backend, runtime in runtimes.items():
            fallback = runtimes.get("cpu") if backend == "vulkan" else None
            option = resource_option(model, runtime, backend, snapshot, installed=model["id"] in installed,
                                     runtime_exists=runtime["id"] in installed_runtimes,
                                     fallback_exists=bool(fallback and fallback["id"] in installed_runtimes),
                                     fallback_runtime=fallback)
            option["measurement"] = measurements.get(f"{model['id']}:{backend}")
            choices.append(option)
        choices.sort(key=lambda option: (not option["available_now"], not option["capacity"], option["backend"] == "cpu"))
        row = model | {"installed": model["id"] in installed, "options": choices, "recommended": False}
        if not choices:
            row["reason"] = ("This processor's AVX2 support could not be confirmed." if snapshot["architecture"] == "x64"
                             and snapshot.get("avx2") is not True else "There is no managed runtime for this platform.")
        rows.append(row)
    usable = [row for row in rows if row["options"] and row["options"][0]["available_now"]]
    accelerated = [row for row in usable if row["options"][0]["backend"] != "cpu"]
    if accelerated:
        comfortable = [row for row in accelerated if row["options"][0]["spare_gib"] >= 1.0]
        preferred = comfortable or accelerated
    else:
        # Prioritize interactive CPU generation over the largest model that
        # can technically load, especially on older or small-memory laptops.
        preferred = [row for row in usable if row["parameters_b"] <= (4 if snapshot["physical_cpu_cores"] >= 4 else 3)]
    # Prefer the balanced model that completed the fictional writing holdout.
    # Larger weights remain selectable, and device-specific calibration can override this default.
    validated_priority = {"qwen35-4b-q4": 2, "qwen35-2b-q4": 1}
    chosen = max(preferred, key=lambda item: (validated_priority.get(item["id"], 0), item["parameters_b"],
                                             item["quantization"] == "Q4_K_M"), default=None)
    measured = []
    for row in usable:
        option = row["options"][0]
        result = option.get("measurement")
        if result and result.get("cases"):
            measured.append((row, result))
    tested = max(measured, key=lambda item: (item[1]["passed_evidence"], item[1]["passed_examples"],
                                            item[1]["tokens_per_second"] or 0), default=None)
    if tested and tested[1]["passed_evidence"] == len(tested[1]["cases"]) and tested[1]["passed_examples"] == len(tested[1]["cases"]):
        # Complete local calibration can outweigh the size-based estimate.
        chosen = tested[0]
    if chosen:
        chosen["recommended"] = True
    capacity_only = [row for row in rows if row["options"] and row["options"][0]["capacity"] and row["parameters_b"] <= 4]
    when_free = max(capacity_only, key=lambda item: (item["parameters_b"], item["quantization"] == "Q4_K_M"), default=None)
    return {"models": rows, "recommended_id": chosen["id"] if chosen else "none",
            "when_memory_free_id": when_free["id"] if not chosen and when_free else None,
            "best_measured_id": tested[0]["id"] if tested else None,
            "no_model": {"id": "none", "name": "Offline writing", "recommended": chosen is None,
                         "reason": "No download or additional inference memory. Selection, editing and checked PDFs remain available."}}
