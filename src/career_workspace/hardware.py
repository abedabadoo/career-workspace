"""Local-only hardware inspection for the optional writing runtime."""
from __future__ import annotations

import platform
from pathlib import Path
import re
import shutil
import subprocess

import psutil

GIB = 1024 ** 3


def gib(value) -> float:
    return round(value / GIB, 2)


def architecture(value: str) -> str:
    return {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64"}.get(value.lower(), value.lower())


def _command(args: list[str], timeout=5) -> str:
    try:
        options = {"creationflags": subprocess.CREATE_NO_WINDOW} if platform.system() == "Windows" else {}
        result = subprocess.run(args, text=True, encoding="utf-8", errors="replace", capture_output=True,
                                timeout=timeout, **options)
        return result.stdout.strip() if result.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _cpu(system: str, arch: str) -> tuple[str, bool | None]:
    name, avx2 = platform.processor(), None
    if system == "Windows":
        import ctypes
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
                name = winreg.QueryValueEx(key, "ProcessorNameString")[0]
        except OSError:
            pass
        if arch == "x64":
            try:
                avx2 = bool(ctypes.windll.kernel32.IsProcessorFeaturePresent(40))
            except (OSError, AttributeError):
                pass
    elif system == "Darwin":
        name = _command(["sysctl", "-n", "machdep.cpu.brand_string"]) or name
        flags = _command(["sysctl", "-n", "machdep.cpu.leaf7_features"])
        if arch == "x64" and flags:
            avx2 = "AVX2" in flags.split()
    elif system == "Linux":
        try:
            info = Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace")
            match = re.search(r"^model name\s*:\s*(.+)", info, re.M)
            if match:
                name = match[1]
            if arch == "x64":
                flags = re.search(r"^flags\s*:\s*(.+)", info, re.M)
                avx2 = "avx2" in flags[1].split() if flags else None
        except OSError:
            pass
    return name.strip() or arch, avx2


def _nvidia_gpus() -> list[dict]:
    command = shutil.which("nvidia-smi")
    if not command:
        return []
    output = _command([command, "--query-gpu=name,memory.total,memory.free", "--format=csv,noheader,nounits"])
    result = []
    for line in output.splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) != 3 or not parts[1].isdigit():
            continue
        result.append({"name": parts[0], "dedicated_gib": round(int(parts[1]) / 1024, 2),
                       "available_gib": round(int(parts[2]) / 1024, 2) if parts[2].isdigit() else None,
                       "backend": "vulkan", "memory_type": "dedicated"})
    return result


def _windows_other_gpus() -> list[dict]:
    # AdapterRAM from WMI can truncate at 4 GiB. The registry's 64-bit
    # memory size is a more reliable installed-capacity figure for AMD cards.
    import winreg

    result = []
    root = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, root) as adapters:
            for index in range(winreg.QueryInfoKey(adapters)[0]):
                identifier = winreg.EnumKey(adapters, index)
                if not identifier.isdigit():
                    continue
                with winreg.OpenKey(adapters, identifier) as adapter:
                    try:
                        name = str(winreg.QueryValueEx(adapter, "DriverDesc")[0])
                    except OSError:
                        continue
                    if not re.search(r"Radeon|NVIDIA|Intel Arc", name, re.I):
                        continue
                    try:
                        value = winreg.QueryValueEx(adapter, "HardwareInformation.qwMemorySize")[0]
                        size = int.from_bytes(value, "little") if isinstance(value, bytes) else int(value)
                    except (OSError, ValueError, TypeError):
                        size = 0
                    if size > 128 * 1024 ** 2 and not any(item["name"] == name for item in result):
                        result.append({"name": name, "dedicated_gib": gib(size), "available_gib": None,
                                       "backend": "vulkan", "memory_type": "dedicated"})
    except OSError:
        pass
    return result


def inspect_hardware(path) -> dict:
    system = platform.system()
    arch = architecture(platform.machine())
    memory, disk, swap = psutil.virtual_memory(), psutil.disk_usage(str(path)), psutil.swap_memory()
    cpu, avx2 = _cpu(system, arch)
    unified = system == "Darwin" and arch == "arm64"
    gpus = []
    if unified:
        gpus = [{"name": "Apple integrated GPU", "dedicated_gib": None, "available_gib": None,
                 "backend": "metal", "memory_type": "unified"}]
    elif system == "Windows":
        gpus = _nvidia_gpus()
        if not gpus:
            gpus = _windows_other_gpus()
    return {
        "system": system, "architecture": arch, "cpu_name": cpu, "avx2": avx2,
        "logical_cpu_threads": psutil.cpu_count(logical=True) or 1,
        "physical_cpu_cores": psutil.cpu_count(logical=False) or 1,
        "total_memory_gib": gib(memory.total), "available_memory_gib": gib(memory.available),
        "free_disk_gib": gib(disk.free), "swap_used_gib": gib(swap.used), "gpus": gpus,
        "unified_memory": unified,
    }
