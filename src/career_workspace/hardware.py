"""Local hardware overview. Model compatibility is a later calibrated step."""
import platform
import psutil


def inspect_hardware(path) -> dict:
    memory = psutil.virtual_memory()
    disk = psutil.disk_usage(str(path))
    gib = 1024 ** 3
    return {
        "system": platform.system(),
        "architecture": platform.machine(),
        "logical_cpu_threads": psutil.cpu_count(logical=True),
        "physical_cpu_cores": psutil.cpu_count(logical=False),
        "total_memory_gib": round(memory.total / gib, 1),
        "available_memory_gib": round(memory.available / gib, 1),
        "free_disk_gib": round(disk.free / gib, 1),
        "model_status": "No AI required for this development build. Model calibration is planned.",
    }
