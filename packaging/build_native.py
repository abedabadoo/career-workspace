"""Build a native, edition-isolated desktop bundle on the target platform."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import zipfile

from career_workspace import VERSION, EDITION
from career_workspace.hardware import architecture

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "dist"


def run():
    system, arch = platform.system(), architecture(platform.machine())
    if (system, arch) not in {("Windows", "x64"), ("Darwin", "x64"), ("Darwin", "arm64")}:
        raise SystemExit("Build on a supported native target.")
    build = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    metadata = ROOT / "build" / "release-build.json"
    metadata.parent.mkdir(exist_ok=True)
    spec_directory = metadata.parent / "spec"
    spec_directory.mkdir(exist_ok=True)
    metadata.write_text(json.dumps({"edition": EDITION, "version": VERSION, "build": build, "system": system, "architecture": arch}))
    args = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--windowed", "--specpath", str(spec_directory),
            "--name", "CareerWorkspace", "--paths", str(ROOT / "src"),
            "--collect-data", "career_workspace", "--collect-data", "resume_engine", "--collect-data", "webview",
            "--collect-submodules", "uvicorn", "--collect-submodules", "webview.platforms",
            "--collect-submodules", "keyring.backends", "--collect-all", "pypdfium2",
            "--hidden-import", "sqlite3", "--hidden-import", "lxml.etree", "--hidden-import", "pydantic_core", "--noupx",
            "--add-data", str(metadata) + ":."]
    if system == "Darwin":
        args += ["--osx-bundle-identifier", "org.careerworkspace.desktop", "--target-architecture", "x86_64" if arch == "x64" else "arm64"]
        if os.environ.get("CW_CODESIGN_IDENTITY"):
            args += ["--codesign-identity", os.environ["CW_CODESIGN_IDENTITY"]]
    args.append(str(ROOT / "packaging" / "entry.py"))
    subprocess.run(args, cwd=ROOT, check=True)
    platform_label = "windows" if system == "Windows" else "macos"
    prefix = f"CareerWorkspace-{VERSION}-{platform_label}-{arch}"
    if system == "Windows":
        bundle = OUTPUT / "CareerWorkspace"
        for notice in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
            shutil.copy2(ROOT / notice, bundle / notice)
        if os.environ.get("CW_WINDOWS_CERT_THUMBPRINT"):
            subprocess.run(["signtool.exe", "sign", "/sha1", os.environ["CW_WINDOWS_CERT_THUMBPRINT"],
                            "/fd", "SHA256", "/tr", "https://timestamp.digicert.com", "/td", "SHA256", str(bundle / "CareerWorkspace.exe")], check=True)
        artifact = Path(shutil.make_archive(str(OUTPUT / (prefix + "-portable")), "zip", OUTPUT, bundle.name))
        compiler = shutil.which("ISCC.exe") or shutil.which("ISCC")
        if not compiler:
            candidates = [Path(os.environ.get("ProgramFiles(x86)", "")) / "Inno Setup 6" / "ISCC.exe",
                          Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe"]
            compiler = next((str(path) for path in candidates if path.is_file()), None)
        if compiler:
            subprocess.run([compiler, f"/DAppVersion={VERSION}", f"/DOutputName={prefix}-setup",
                            str(ROOT / "packaging" / "windows.iss")], check=True, cwd=ROOT)
            installer = OUTPUT / (prefix + "-setup.exe")
            if os.environ.get("CW_WINDOWS_CERT_THUMBPRINT"):
                subprocess.run(["signtool.exe", "sign", "/sha1", os.environ["CW_WINDOWS_CERT_THUMBPRINT"],
                                "/fd", "SHA256", "/tr", "https://timestamp.digicert.com", "/td", "SHA256", str(installer)], check=True)
    else:
        bundle = OUTPUT / "CareerWorkspace.app"
        # Resources are part of a signed application; copy distribution notices alongside the app.
        distribution = OUTPUT / "mac-distribution"
        distribution.mkdir(exist_ok=True)
        for notice in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
            shutil.copy2(ROOT / notice, distribution / notice)
        subprocess.run(["ditto", str(bundle), str(distribution / bundle.name)], check=True)
        artifact = OUTPUT / (prefix + ".dmg")
        subprocess.run(["hdiutil", "create", "-ov", "-volname", "Career Workspace", "-srcfolder", str(distribution),
                        "-format", "UDZO", str(artifact)], check=True)
        if os.environ.get("CW_CODESIGN_IDENTITY") and os.environ.get("CW_NOTARY_PROFILE"):
            subprocess.run(["codesign", "--force", "--sign", os.environ["CW_CODESIGN_IDENTITY"], str(artifact)], check=True)
            subprocess.run(["xcrun", "notarytool", "submit", str(artifact), "--keychain-profile", os.environ["CW_NOTARY_PROFILE"], "--wait"], check=True)
            subprocess.run(["xcrun", "stapler", "staple", str(artifact)], check=True)
    results = []
    for item in OUTPUT.glob(prefix + "*"):
        if item.is_file():
            with item.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            verified = False
            if item.suffix == ".exe" and system == "Windows":
                check = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                    "(Get-AuthenticodeSignature -LiteralPath $env:CW_NATIVE_VERIFY_PATH).Status.ToString()"], capture_output=True, text=True,
                    env=os.environ | {"CW_NATIVE_VERIFY_PATH": str(item)})
                verified = check.stdout.strip() == "Valid"
            elif item.suffix == ".dmg" and system == "Darwin":
                check = subprocess.run(["spctl", "--assess", "--type", "open", "--context", "context:primary-signature", str(item)], capture_output=True)
                verified = check.returncode == 0
            results.append({"filename": item.name, "sha256": digest, "bytes": item.stat().st_size, "native_signed": verified})
    (OUTPUT / (prefix + "-build.json")).write_text(json.dumps({"edition": EDITION, "version": VERSION,
        "build": build, "system": system, "architecture": arch, "artifacts": results}, indent=2))
    print("Created", artifact)


if __name__ == "__main__":
    run()
