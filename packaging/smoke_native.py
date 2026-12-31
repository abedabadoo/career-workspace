"""Check an actual frozen executable with an isolated empty workspace."""
import json
import os
import argparse
from pathlib import Path
import platform
import subprocess
import tempfile
import time
from io import BytesIO

import httpx
import pdfplumber

root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--installer", action="store_true", help="Exercise native installation on a disposable CI runner.")
args = parser.parse_args()
windows = platform.system() == "Windows"
exe = root / "dist" / ("CareerWorkspace/CareerWorkspace.exe" if windows else "CareerWorkspace.app/Contents/MacOS/CareerWorkspace")
with tempfile.TemporaryDirectory(prefix="career-workspace-package-check-") as temporary:
    directory = Path(temporary)
    mount = None
    uninstall = None
    if args.installer:
        if not os.environ.get("CI"):
            raise SystemExit("Installer smoke tests require a disposable CI runner.")
        if windows:
            installer, = (root / "dist").glob("*-setup.exe")
            install = directory / "installed"
            subprocess.run([str(installer), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", f"/DIR={install}"], check=True, timeout=150)
            exe = install / "CareerWorkspace.exe"
            uninstall = install / "unins000.exe"
        else:
            disk, = (root / "dist").glob("*.dmg")
            mount = directory / "mounted"
            mount.mkdir()
            subprocess.run(["hdiutil", "attach", "-readonly", "-nobrowse", "-mountpoint", str(mount), str(disk)], check=True, timeout=90)
            application = directory / "CareerWorkspace.app"
            subprocess.run(["ditto", str(mount / application.name), str(application)], check=True, timeout=90)
            subprocess.run(["hdiutil", "detach", str(mount)], check=True, timeout=90)
            mount = None
            exe = application / "Contents/MacOS/CareerWorkspace"
            expected_arch = "arm64" if platform.machine() == "arm64" else "x86_64"
            assert subprocess.check_output(["lipo", "-archs", str(exe)], text=True).strip() == expected_arch
    assert exe.is_file(), exe
    ready = directory / "ready.json"
    process = subprocess.Popen([str(exe), "--serve", "--data-dir", str(directory / "workspace"), "--ready-file", str(ready)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 40
        while not ready.exists() and process.poll() is None and time.monotonic() < deadline:
            time.sleep(.2)
        assert ready.exists(), "Packaged service did not become ready"
        info = json.loads(ready.read_text())
        with httpx.Client(base_url=info["origin"], trust_env=False, timeout=30) as client:
            health = client.get("/api/health").json()
            assert health["edition"] == "career-workspace-public" and health["ok"]
            assert client.post("/api/session", headers={"Origin":info["origin"]},
                               json={"launch_token":info["url"].split("launch=")[1]}).is_success
            state = client.get("/api/state").json()
            assert state["profile"]["name"] == "" and not state["jobs"] and not state["documents"]
            assert client.get("/api/models").is_success
            headers = {"Origin": info["origin"]}
            def submit(path, data, method="POST"):
                response = client.request(method, path, headers=headers, json=data)
                assert response.is_success, response.text
                return response.json()
            profile = {"name": "Jordan Morgan", "skills": ["SQL", "Python", "Inventory control"], "interests": ["Ceramics"],
                       "roles": [{"company": "Example Logistics", "title": "Operations Associate", "dates": "2022 - 2025",
                                  "bullets": [{"text": "Reconciled 120 weekly shipment records using SQL."},
                                              {"text": "Documented equipment checks and resolved inventory discrepancies."}]}]}
            submit("/api/profile", {"expected_revision": 0, "profile": profile}, "PUT")
            job = submit("/api/jobs", {"company": "Example Systems", "title": "Operations Analyst",
                                       "url": "https://example.invalid/jobs/1", "description": "Required qualifications: SQL and inventory control."})
            draft = submit("/api/editor/drafts", {"expected_revision": 1, "target": {"job_id": job["id"]}, "mode": "verified"})
            base = f"/api/editor/drafts/{draft['id']}"
            task = submit(base + "/build", {"expected_revision": draft["revision"]})
            deadline = time.monotonic() + 45
            while task["status"] in {"queued", "running"} and time.monotonic() < deadline:
                time.sleep(.25)
                task = client.get(f"/api/editor/tasks/{task['id']}").json()
            assert task["status"] == "completed", task
            draft = client.get(base).json()
            document = submit(base + "/save", {"expected_revision": draft["revision"], "reviewed_ids": []})
            resume = client.get(f"/api/documents/{document['id']}/pdf")
            assert resume.is_success
            with pdfplumber.open(BytesIO(resume.content)) as pdf:
                assert len(pdf.pages) == 1
                content = pdf.pages[0].extract_text()
                assert "Ceramics" in content and "SQL" in content
            cover = submit("/api/cover", {"job_id": job["id"]})
            letter = submit(f"/api/cover/{cover['id']}/save", {"revision": cover["revision"], "confirmed": True})
            assert client.get(f"/api/documents/{letter['id']}/pdf").content.startswith(b"%PDF")
            submit(f"/api/jobs/{job['id']}/state", {"state": "applied"})
            assert client.get("/api/state").json()["jobs"][0]["state"] == "applied"
            archive = client.post("/api/archive/export", headers=headers, json={"scopes": ["profile", "applications", "documents"]})
            assert archive.is_success and len(archive.content) > 100
        print("Native package service verified", platform.system(), platform.machine(), health["version"])
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)
        if uninstall:
            subprocess.run([str(uninstall), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], check=True, timeout=90)
            assert not exe.exists(), "Native uninstall left the executable behind."
            assert (directory / "workspace" / "workspace.sqlite3").exists(), "Uninstall removed the applicant workspace."
