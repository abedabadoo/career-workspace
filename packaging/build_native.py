"""Build a native, edition-isolated desktop bundle on the target platform."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import plistlib
import shutil
import subprocess
import sys

from career_workspace import VERSION, EDITION
from career_workspace.hardware import architecture
from career_core.workspace import SCHEMA
from brand_icon import build_icon

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "dist"
METADATA = ROOT / "build" / "release-build.json"


def release_metadata():
    system, arch = platform.system(), architecture(platform.machine())
    if (system, arch) not in {("Windows", "x64"), ("Darwin", "x64"), ("Darwin", "arm64")}:
        raise SystemExit("Build on a supported native target.")
    build = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    catalog = ROOT / "src" / "career_workspace" / "model_catalog.json"
    return {"edition": EDITION, "version": VERSION, "build": build, "system": system, "architecture": arch,
            "protocol": 1, "schema": SCHEMA, "catalog_sha256": hashlib.sha256(catalog.read_bytes()).hexdigest()}


def artifact_prefix(metadata):
    platform_label = "windows" if metadata["system"] == "Windows" else "macos"
    return f"RoleTenon-{metadata['version']}-{platform_label}-{metadata['architecture']}"


def frozen_bundle(metadata):
    return OUTPUT / ("CareerWorkspace" if metadata["system"] == "Windows" else "CareerWorkspace.app")


def verify_windows(path):
    # A valid Authenticode signature and timestamp are required for a public installer.
    script = (
        "$s = Get-AuthenticodeSignature -LiteralPath $env:CW_NATIVE_VERIFY_PATH; "
        "if ($s.Status -eq 'Valid' -and $null -ne $s.TimeStamperCertificate) { 'Valid' }"
    )
    result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, text=True,
                            env=os.environ | {"CW_NATIVE_VERIFY_PATH": str(path)})
    return result.returncode == 0 and result.stdout.strip() == "Valid"


def _check(command):
    return subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def verify_mac_app(path):
    return (_check(["codesign", "--verify", "--deep", "--strict", str(path)])
            and _check(["xcrun", "stapler", "validate", str(path)])
            and _check(["spctl", "--assess", "--type", "execute", str(path)]))


def verify_mac_disk(path):
    return (_check(["hdiutil", "verify", str(path)])
            and _check(["codesign", "--verify", "--strict", str(path)])
            and _check(["xcrun", "stapler", "validate", str(path)])
            and _check(["spctl", "--assess", "--type", "open", "--context", "context:primary-signature", str(path)]))


def notarize(path):
    profile = os.environ.get("CW_NOTARY_PROFILE")
    if profile:
        credentials = ["--keychain-profile", profile]
    elif all(os.environ.get(key) for key in ("CW_NOTARY_KEY_PATH", "CW_NOTARY_KEY_ID", "CW_NOTARY_ISSUER")):
        credentials = ["--key", os.environ["CW_NOTARY_KEY_PATH"], "--key-id", os.environ["CW_NOTARY_KEY_ID"],
                       "--issuer", os.environ["CW_NOTARY_ISSUER"]]
    else:
        raise SystemExit("A developer notarization credential is required for this signed build.")
    result = subprocess.run(["xcrun", "notarytool", "submit", str(path), *credentials, "--wait",
                             "--output-format", "json"], capture_output=True, text=True)
    try:
        receipt = json.loads(result.stdout)
    except ValueError:
        receipt = {}
    if result.returncode or receipt.get("status") != "Accepted":
        if receipt.get("id"):
            # The notary submission identifier lets the maintainer retrieve the diagnostic log.
            print("Notarization submission:", receipt["id"])
        raise SystemExit(f"Apple did not accept the notarization submission: {receipt.get('status', 'unknown')}.")
    print("Notarization accepted:", receipt.get("id"))


def build_bundle(metadata):
    system, arch = metadata["system"], metadata["architecture"]
    METADATA.parent.mkdir(exist_ok=True)
    spec_directory = METADATA.parent / "spec"
    spec_directory.mkdir(exist_ok=True)
    METADATA.write_text(json.dumps(metadata), encoding="utf-8")
    icon = build_icon(spec_directory, system)
    args = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--windowed", "--specpath", str(spec_directory),
            "--name", "CareerWorkspace", "--icon", str(icon), "--paths", str(ROOT / "src"),
            "--collect-data", "career_workspace", "--collect-data", "resume_engine", "--collect-data", "webview",
            "--collect-submodules", "uvicorn", "--collect-submodules", "webview.platforms",
            "--collect-submodules", "keyring.backends", "--collect-all", "pypdfium2",
            "--hidden-import", "sqlite3", "--hidden-import", "lxml.etree", "--hidden-import", "pydantic_core", "--noupx",
            "--add-data", str(METADATA) + ":."]
    if system == "Windows":
        numbers = tuple(int(part) for part in VERSION.split("-", 1)[0].split(".")) + (0,)
        version_info = spec_directory / "version-info.txt"
        version_info.write_text(
            f"VSVersionInfo(ffi=FixedFileInfo(filevers={numbers!r}, prodvers={numbers!r}, "
            "mask=0x3f, flags=0, OS=0x40004, fileType=1, subtype=0, date=(0, 0)), "
            "kids=[StringFileInfo([StringTable('040904B0', ["
            f"StringStruct('ProductName', 'RoleTenon'), StringStruct('ProductVersion', '{VERSION}'), "
            f"StringStruct('FileVersion', '{VERSION}'), StringStruct('FileDescription', 'RoleTenon'), "
            "StringStruct('OriginalFilename', 'CareerWorkspace.exe')])]), VarFileInfo([VarStruct('Translation', [1033, 1200])])])",
            encoding="utf-8")
        args += ["--version-file", str(version_info)]
    if system == "Darwin":
        args += ["--osx-bundle-identifier", "org.careerworkspace.desktop", "--target-architecture", "x86_64" if arch == "x64" else "arm64"]
        if os.environ.get("CW_CODESIGN_IDENTITY"):
            args += ["--codesign-identity", os.environ["CW_CODESIGN_IDENTITY"]]
    args.append(str(ROOT / "packaging" / "entry.py"))
    subprocess.run(args, cwd=ROOT, check=True)
    if system == "Windows":
        bundle = frozen_bundle(metadata)
        for notice in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
            shutil.copy2(ROOT / notice, bundle / notice)
        if os.environ.get("CW_WINDOWS_CERT_THUMBPRINT"):
            subprocess.run(["signtool.exe", "sign", "/sha1", os.environ["CW_WINDOWS_CERT_THUMBPRINT"],
                            "/fd", "SHA256", "/tr", "https://timestamp.digicert.com", "/td", "SHA256", str(bundle / "CareerWorkspace.exe")], check=True)
    else:
        bundle = frozen_bundle(metadata)
        plist = bundle / "Contents" / "Info.plist"
        with plist.open("rb") as stream:
            info = plistlib.load(stream)
        info.update(CFBundleDisplayName="RoleTenon", CFBundleName="RoleTenon",
                    CFBundleShortVersionString=VERSION, CFBundleVersion=VERSION)
        with plist.open("wb") as stream:
            plistlib.dump(info, stream, sort_keys=False)
        identity = os.environ.get("CW_CODESIGN_IDENTITY")
        signing_options = ["--options", "runtime", "--timestamp"] if identity else []
        subprocess.run(["codesign", "--force", *signing_options, "--sign", identity or "-", str(bundle)], check=True)
        subprocess.run(["codesign", "--verify", "--deep", "--strict", str(bundle)], check=True)


def package_bundle(metadata, require_trusted):
    system = metadata["system"]
    prefix = artifact_prefix(metadata)
    bundle = frozen_bundle(metadata)
    if not bundle.is_dir():
        raise SystemExit("Build the application bundle first.")
    if system == "Windows":
        if require_trusted and not verify_windows(bundle / "CareerWorkspace.exe"):
            raise SystemExit("The application executable must have a trusted, timestamped signature before packaging.")
        artifact = Path(shutil.make_archive(str(OUTPUT / (prefix + "-portable")), "zip", OUTPUT, bundle.name))
        compiler = shutil.which("ISCC.exe") or shutil.which("ISCC")
        if not compiler:
            candidates = [Path(os.environ.get("ProgramFiles(x86)", "")) / "Inno Setup 6" / "ISCC.exe",
                          Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe"]
            compiler = next((str(path) for path in candidates if path.is_file()), None)
        if compiler:
            subprocess.run([compiler, f"/DAppVersion={VERSION}", f"/DAppNumericVersion={VERSION.split('-', 1)[0]}", f"/DOutputName={prefix}-setup",
                            str(ROOT / "packaging" / "windows.iss")], check=True, cwd=ROOT)
            installer = OUTPUT / (prefix + "-setup.exe")
            if os.environ.get("CW_WINDOWS_CERT_THUMBPRINT"):
                subprocess.run(["signtool.exe", "sign", "/sha1", os.environ["CW_WINDOWS_CERT_THUMBPRINT"],
                                "/fd", "SHA256", "/tr", "https://timestamp.digicert.com", "/td", "SHA256", str(installer)], check=True)
        elif require_trusted:
            raise SystemExit("Install Inno Setup to build a trusted Windows installer.")
    else:
        identity = os.environ.get("CW_CODESIGN_IDENTITY")
        if require_trusted and not identity:
            raise SystemExit("A Developer ID Application identity is required.")
        if identity:
            subprocess.run(["codesign", "--verify", "--deep", "--strict", str(bundle)], check=True)
            zipped_app = METADATA.parent / "notarize-app.zip"
            zipped_app.unlink(missing_ok=True)
            subprocess.run(["ditto", "-c", "-k", "--keepParent", str(bundle), str(zipped_app)], check=True)
            notarize(zipped_app)
            subprocess.run(["xcrun", "stapler", "staple", str(bundle)], check=True)
            zipped_app.unlink(missing_ok=True)
            if not verify_mac_app(bundle):
                raise SystemExit("The notarized application bundle did not pass Gatekeeper checks.")
        # Resources are part of a signed application; copy distribution notices alongside the app.
        distribution = OUTPUT / "mac-distribution"
        distribution.mkdir(exist_ok=True)
        for notice in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
            shutil.copy2(ROOT / notice, distribution / notice)
        subprocess.run(["ditto", str(bundle), str(distribution / bundle.name)], check=True)
        artifact = OUTPUT / (prefix + ".dmg")
        subprocess.run(["hdiutil", "create", "-ov", "-volname", "RoleTenon", "-srcfolder", str(distribution),
                        "-format", "UDZO", str(artifact)], check=True)
        if identity:
            subprocess.run(["codesign", "--force", "--timestamp", "--sign", identity, str(artifact)], check=True)
            notarize(artifact)
            subprocess.run(["xcrun", "stapler", "staple", str(artifact)], check=True)
            if not verify_mac_disk(artifact):
                raise SystemExit("The notarized disk image did not pass Gatekeeper checks.")
    print("Created", artifact)


def write_receipt(metadata, require_trusted):
    system = metadata["system"]
    prefix = artifact_prefix(metadata)
    bundle = frozen_bundle(metadata)
    app_verified = (verify_windows(bundle / "CareerWorkspace.exe") if system == "Windows" else verify_mac_app(bundle))
    installer_suffix = "-setup.exe" if system == "Windows" else ".dmg"
    results = []
    for item in sorted(OUTPUT.glob(prefix + "*")):
        if item.is_file() and item.suffix in {".exe", ".dmg", ".zip"}:
            with item.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            verified = False
            if item.name.endswith(installer_suffix) and app_verified:
                verified = verify_windows(item) if system == "Windows" else verify_mac_disk(item)
            results.append({"filename": item.name, "sha256": digest, "bytes": item.stat().st_size, "native_signed": verified})
    if require_trusted and not any(item["filename"].endswith(installer_suffix) and item["native_signed"] for item in results):
        raise SystemExit("A verified native installer and its verified application bundle are required.")
    (OUTPUT / (prefix + "-build.json")).write_text(json.dumps(metadata | {
        "app_verified": app_verified, "artifacts": results}, indent=2), encoding="utf-8")


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", choices=("all", "bundle", "installer", "receipt"), default="all")
    parser.add_argument("--require-trusted", action="store_true")
    args = parser.parse_args()
    metadata = release_metadata()
    if args.stage in {"all", "bundle"}:
        build_bundle(metadata)
    else:
        if not METADATA.is_file() or json.loads(METADATA.read_text(encoding="utf-8")) != metadata:
            raise SystemExit("The staged bundle does not match this exact source revision and architecture.")
    if args.stage in {"all", "installer"}:
        package_bundle(metadata, args.require_trusted)
    if args.stage in {"all", "receipt"}:
        write_receipt(metadata, args.require_trusted)


if __name__ == "__main__":
    run()
