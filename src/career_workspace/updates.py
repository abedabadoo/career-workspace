"""Authenticated release metadata and user-approved native installer handoff."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import platform
import re
import sqlite3
import subprocess
import threading

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from career_core.workspace import EDITION, SCHEMA, WorkspaceError
from . import VERSION
from .draft_store import local_directory
from .hardware import architecture
from .model_downloads import download_asset, verified_file


TRUST = json.loads(Path(__file__).with_name("update_trust.json").read_text(encoding="utf-8"))
REPOSITORY = TRUST["repository"]


def version_key(value):
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)(?:-(alpha|beta|rc)\.(\d+))?", value)
    if not match:
        raise ValueError("Invalid release version")
    return tuple(int(item) for item in match.groups()[:3]) + ({None: 3, "rc": 2, "beta": 1, "alpha": 0}[match[4]], int(match[5] or 0))


def verified_manifest(raw, signature, *, current=VERSION, channel="stable", system=None, arch=None, release_tag=None):
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(TRUST["ed25519_public"])).verify(base64.b64decode(signature, validate=True), raw)
        data = json.loads(raw)
        if data["edition"] != EDITION or data["repository"] != REPOSITORY or version_key(data["version"]) <= version_key(current):
            return None
        if channel == "stable" and "-" in data["version"]:
            return None
        if data["tag"] != "v" + data["version"] or (release_tag and release_tag != data["tag"]):
            raise ValueError("Release tag does not match the signed version")
        if (data["protocol"] != 1 or type(data["schema"]) is not int or data["schema"] < SCHEMA
                or not re.fullmatch(r"[0-9a-f]{40}", data["build"])
                or not re.fullmatch(r"[0-9a-f]{64}", data["catalog_sha256"])):
            raise ValueError("Invalid release build identity")
        system = system or platform.system()
        arch = arch or architecture(platform.machine())
        suitable = []
        for item in data["assets"]:
            if item["system"] != system or item["architecture"] != arch:
                continue
            if item["native_signed"] is not True or not re.fullmatch(r"[0-9a-f]{64}", item["sha256"]) or type(item["bytes"]) is not int or item["bytes"] <= 0:
                continue
            expected = f"https://github.com/{REPOSITORY}/releases/download/{data['tag']}/{item['filename']}"
            if item["url"] != expected or Path(item["filename"]).name != item["filename"]:
                continue
            suffix = f"windows-{arch}-setup.exe" if system == "Windows" else f"macos-{arch}.dmg"
            if item["filename"] != f"RoleTenon-{data['version']}-{suffix}":
                continue
            suitable.append(item | {"version": data["version"], "tag": data["tag"], "schema": data["schema"], "build": data["build"]})
        if len(suitable) > 1:
            raise ValueError("Ambiguous native installer")
        return suitable[0] if suitable else None
    except Exception as exc:
        raise WorkspaceError("Release metadata failed its authenticity or integrity check.") from exc
    return None


class Updater:
    def __init__(self, workspace):
        self.workspace = workspace
        self.install_lock = threading.Lock()

    def preferences(self):
        return self.workspace.setting("update_preferences", {"channel": "stable", "automatic": False})

    def configure(self, channel, automatic):
        if channel not in {"stable", "beta"}:
            raise WorkspaceError("Choose the stable or beta release channel.")
        result = {"channel": channel, "automatic": automatic}
        self.workspace.save_setting("update_preferences", result)
        return result

    def check(self):
        try:
            with httpx.Client(timeout=10, trust_env=False, follow_redirects=True, headers={"Accept": "application/vnd.github+json"}) as client:
                response = client.get(f"https://api.github.com/repos/{REPOSITORY}/releases", params={"per_page": 10})
                response.raise_for_status()
                channel = self.preferences()["channel"]
                candidates = []
                manual_releases = []
                system, arch = platform.system(), architecture(platform.machine())
                for release in response.json():
                    if release.get("draft") or (channel == "stable" and release.get("prerelease")):
                        continue
                    assets = {item["name"]: item["browser_download_url"] for item in release.get("assets", [])}
                    if not {"manifest.json", "manifest.sig"} <= assets.keys():
                        tag = release.get("tag_name", "")
                        version = tag.removeprefix("v")
                        if (system, arch) not in {("Windows", "x64"), ("Darwin", "x64"), ("Darwin", "arm64")}:
                            continue
                        if not re.fullmatch(r"v\d+\.\d+\.\d+(?:-(?:alpha|beta|rc)\.\d+)?", tag):
                            continue
                        newer = version_key(version) > version_key(VERSION)
                        if channel == "stable" and "-" in version:
                            continue
                        suffix = f"windows-{arch}-setup.exe" if system == "Windows" else f"macos-{arch}.dmg"
                        filename = f"RoleTenon-{version}-{suffix}"
                        expected = f"https://github.com/{REPOSITORY}/releases/download/{tag}/{filename}"
                        if newer and not {"manifest.json", "manifest.sig"} & assets.keys() and assets.get(filename) == expected:
                            manual_releases.append(version)
                        continue
                    tag = release["tag_name"]
                    prefix = f"https://github.com/{REPOSITORY}/releases/download/{tag}/"
                    if assets["manifest.json"] != prefix + "manifest.json" or assets["manifest.sig"] != prefix + "manifest.sig":
                        continue
                    raw = client.get(assets["manifest.json"])
                    sig = client.get(assets["manifest.sig"])
                    raw.raise_for_status()
                    sig.raise_for_status()
                    if len(raw.content) > 100000 or len(sig.content) > 1024:
                        continue
                    item = verified_manifest(raw.content, sig.content.strip(), channel=channel, release_tag=tag)
                    if item:
                        candidates.append(item | {"manifest": base64.b64encode(raw.content).decode(),
                                                  "signature": sig.content.strip().decode("ascii")})
                if candidates:
                    item = max(candidates, key=lambda candidate: version_key(candidate["version"]))
                    self.workspace.save_setting("verified_update", item)
                    return {"available": True, "version": item["version"], "sha256": item["sha256"],
                            "message": f"Verified release {item['version']} is available."}
                if manual_releases:
                    version = max(manual_releases, key=version_key)
                    self.workspace.save_setting("verified_update", None)
                    return {"available": False, "manual_version": version,
                            "manual_url": f"https://github.com/{REPOSITORY}/releases/tag/v{version}",
                            "message": f"Version {version} is available for manual download. A verified installer is pending."}
        except (httpx.HTTPError, ValueError, WorkspaceError) as exc:
            return {"available": False, "message": "The update channel could not be authenticated or reached. Retry later."}
        self.workspace.save_setting("verified_update", None)
        return {"available": False, "message": "No newer signed installer is available on your selected channel."}

    def install(self, version, digest):
        if not self.install_lock.acquire(blocking=False):
            raise WorkspaceError("An installer is already being prepared.")
        try:
            return self._install(version, digest)
        finally:
            self.install_lock.release()

    def _install(self, version, digest):
        # Re-read and reauthenticate the remote manifest before accepting an installer.
        if not self.check()["available"]:
            raise WorkspaceError("No newer verified installer is available.")
        item = self.workspace.setting("verified_update", None)
        if item["version"] != version or item["sha256"] != digest:
            raise WorkspaceError("The available release changed. Check for updates again before installing.")
        directory = local_directory(self.workspace.root, "updates", item["version"])
        path = download_asset(item, directory)
        command = self.native_command(path)
        metadata = {"manifest": item["manifest"], "signature": item["signature"]}
        cache = directory / "signed-release.json"
        if cache.is_symlink():
            raise WorkspaceError("The update cache is not a safe local file.")
        cache.write_text(json.dumps(metadata), encoding="utf-8")
        checkpoint = self.checkpoint(item)
        subprocess.Popen(command)
        return {"started": True, "checkpoint": checkpoint.name}

    @staticmethod
    def native_command(path):
        if platform.system() == "Windows":
            # Authenticode must be trusted by the OS in addition to the manifest digest.
            script = "$s=Get-AuthenticodeSignature -LiteralPath $env:CW_NATIVE_VERIFY_PATH; if ($s.Status -eq 'Valid' -and $null -ne $s.TimeStamperCertificate) { 'Valid' }"
            result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                                    capture_output=True, text=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW,
                                    env=os.environ | {"CW_NATIVE_VERIFY_PATH": str(path)})
            if result.stdout.strip() != "Valid":
                raise WorkspaceError("Windows could not verify the installer's trusted code signature.")
            command = [str(path)]
        elif platform.system() == "Darwin":
            result = subprocess.run(["spctl", "--assess", "--type", "open", "--context", "context:primary-signature", str(path)],
                                    capture_output=True, timeout=30)
            if result.returncode != 0:
                raise WorkspaceError("macOS could not verify the notarized installer.")
            command = ["open", str(path)]
        else:
            raise WorkspaceError("Use the verified release instructions for this platform.")
        return command

    def rollback_options(self):
        root = local_directory(self.workspace.root, "updates")
        options = []
        for directory in root.iterdir():
            if not directory.is_dir() or directory.is_symlink() or directory.is_junction():
                continue
            cache = directory / "signed-release.json"
            if not cache.is_file() or cache.is_symlink() or cache.stat().st_size > 150000:
                continue
            try:
                saved = json.loads(cache.read_text(encoding="utf-8"))
                item = verified_manifest(base64.b64decode(saved["manifest"], validate=True),
                                         saved["signature"], current="0.0.0", channel="beta")
                if (item and directory.name == item["version"] and item["schema"] == SCHEMA
                        and version_key(item["version"]) < version_key(VERSION)
                        and (directory / item["filename"]).is_file()):
                    options.append(item)
            except (ValueError, OSError, WorkspaceError, KeyError):
                continue
        return sorted(options, key=lambda item: version_key(item["version"]), reverse=True)

    def rollback(self, version, digest):
        if not self.install_lock.acquire(blocking=False):
            raise WorkspaceError("An installer is already being prepared.")
        try:
            item = next((item for item in self.rollback_options() if item["version"] == version and item["sha256"] == digest), None)
            if not item:
                raise WorkspaceError("The selected cached installer is unavailable or has an incompatible workspace schema.")
            path = local_directory(self.workspace.root, "updates", version) / item["filename"]
            if not verified_file(path, item):
                raise WorkspaceError("The cached installer failed its integrity check.")
            command = self.native_command(path)
            checkpoint = self.checkpoint(item)
            subprocess.Popen(command)
            return {"started": True, "checkpoint": checkpoint.name}
        finally:
            self.install_lock.release()

    def checkpoint(self, item):
        """Create a consistent local database snapshot before a native upgrade."""
        directory = local_directory(self.workspace.root, "updates", "checkpoints")
        name = f"{VERSION}-to-{item['version']}-{os.urandom(6).hex()}.sqlite3"
        path = directory / name
        try:
            with self.workspace.connection() as source, sqlite3.connect(path) as target:
                source.backup(target)
                if target.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise WorkspaceError("The upgrade checkpoint could not be verified.")
            if platform.system() != "Windows":
                path.chmod(0o600)
        except Exception:
            path.unlink(missing_ok=True)
            raise
        return path

    def restore_checkpoint(self, filename):
        """Recover with the desktop stopped; retain the current database first."""
        if not re.fullmatch(r"[0-9A-Za-z.-]+\.sqlite3", filename):
            raise WorkspaceError("Choose the filename of a local upgrade checkpoint.")
        path = local_directory(self.workspace.root, "updates", "checkpoints") / filename
        if not path.is_file() or path.is_symlink():
            raise WorkspaceError("The local upgrade checkpoint was not found.")
        with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as source:
            if (source.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
                    or source.execute("PRAGMA user_version").fetchone()[0] > SCHEMA):
                raise WorkspaceError("The upgrade checkpoint is damaged or requires a newer application.")
            names = {row[0] for row in source.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"jobs", "documents", "settings"} <= names:
                raise WorkspaceError("The checkpoint does not contain a RoleTenon database.")
            retained = self.checkpoint({"version": "recovery"})
            with self.workspace.connection() as target:
                source.backup(target)
        return retained
