"""Check an actual frozen executable with an isolated empty workspace."""
import json
import os
from pathlib import Path
import platform
import subprocess
import tempfile
import time

import httpx

root = Path(__file__).resolve().parents[1]
exe = root / "dist" / ("CareerWorkspace/CareerWorkspace.exe" if platform.system() == "Windows"
                        else "CareerWorkspace.app/Contents/MacOS/CareerWorkspace")
assert exe.is_file(), exe
with tempfile.TemporaryDirectory(prefix="career-workspace-package-check-") as temporary:
    directory = Path(temporary)
    ready = directory / "ready.json"
    process = subprocess.Popen([str(exe), "--serve", "--data-dir", str(directory / "workspace"), "--ready-file", str(ready)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 40
        while not ready.exists() and process.poll() is None and time.monotonic() < deadline:
            time.sleep(.2)
        assert ready.exists(), "Packaged service did not become ready"
        info = json.loads(ready.read_text())
        with httpx.Client(base_url=info["origin"], trust_env=False) as client:
            health = client.get("/api/health").json()
            assert health["edition"] == "career-workspace-public" and health["ok"]
            assert client.post("/api/session", headers={"Origin":info["origin"]},
                               json={"launch_token":info["url"].split("launch=")[1]}).is_success
            state = client.get("/api/state").json()
            assert state["profile"]["name"] == "" and not state["jobs"] and not state["documents"]
            assert client.get("/api/models").is_success
        print("Native package service verified", platform.system(), platform.machine(), health["version"])
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
