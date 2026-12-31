"""Authenticated release metadata and user-approved native installer handoff."""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
from urllib.parse import urlsplit

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from career_core.workspace import EDITION, WorkspaceError
from . import VERSION
from .draft_store import local_directory
from .hardware import architecture
from .model_downloads import download_asset


TRUST = json.loads(Path(__file__).with_name("update_trust.json").read_text(encoding="utf-8"))
REPOSITORY = TRUST["repository"]


def version_key(value):
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)(?:-(alpha|beta|rc)\.(\d+))?", value)
    if not match:
        raise ValueError("Invalid release version")
    return tuple(int(item) for item in match.groups()[:3]) + ({None: 3, "rc": 2, "beta": 1, "alpha": 0}[match[4]], int(match[5] or 0))


def verified_manifest(raw, signature, *, current=VERSION, channel="stable", system=None, arch=None):
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(TRUST["ed25519_public"])).verify(base64.b64decode(signature, validate=True), raw)
        data = json.loads(raw)
        if data["edition"] != EDITION or data["repository"] != REPOSITORY or version_key(data["version"]) <= version_key(current):
            return None
        if channel == "stable" and "-" in data["version"]:
            return None
        system = system or platform.system()
        arch = arch or architecture(platform.machine())
        for item in data["assets"]:
            if item["system"] != system or item["architecture"] != arch:
                continue
            if not item["native_signed"] or not re.fullmatch(r"[0-9a-f]{64}", item["sha256"]) or item["bytes"] <= 0:
                continue
            expected = f"https://github.com/{REPOSITORY}/releases/download/{data['tag']}/{item['filename']}"
            if item["url"] != expected or Path(item["filename"]).name != item["filename"]:
                continue
            if not item["filename"].lower().endswith(".exe" if system == "Windows" else ".dmg"):
                continue
            return item | {"version": data["version"], "tag": data["tag"]}
    except Exception as exc:
        raise WorkspaceError("Release metadata failed its authenticity or integrity check.") from exc
    return None


class Updater:
    def __init__(self, workspace):
        self.workspace = workspace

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
                for release in response.json():
                    if release.get("draft") or (channel == "stable" and release.get("prerelease")):
                        continue
                    assets = {item["name"]: item["browser_download_url"] for item in release.get("assets", [])}
                    if not {"manifest.json", "manifest.sig"} <= assets.keys():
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
                    item = verified_manifest(raw.content, sig.content.strip(), channel=channel)
                    if item:
                        self.workspace.save_setting("verified_update", item)
                        return {"available": True, "version": item["version"], "message": f"Verified release {item['version']} is available."}
        except (httpx.HTTPError, ValueError, WorkspaceError) as exc:
            return {"available": False, "message": "The update channel could not be authenticated or reached. Retry later."}
        self.workspace.save_setting("verified_update", None)
        return {"available": False, "message": "No newer signed installer is available on your selected channel."}

    def install(self):
        # Re-read and reauthenticate the remote manifest before accepting an installer.
        if not self.check()["available"]:
            raise WorkspaceError("No newer verified installer is available.")
        item = self.workspace.setting("verified_update", None)
        directory = local_directory(self.workspace.root, "updates", item["version"])
        path = download_asset(item, directory)
        if platform.system() == "Windows":
            # Authenticode must be trusted by the OS in addition to the manifest digest.
            script = "(Get-AuthenticodeSignature -LiteralPath $env:CW_NATIVE_VERIFY_PATH).Status.ToString()"
            result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                                    capture_output=True, text=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW,
                                    env=os.environ | {"CW_NATIVE_VERIFY_PATH": str(path)})
            if result.stdout.strip() != "Valid":
                raise WorkspaceError("Windows could not verify the installer's trusted code signature.")
            subprocess.Popen([str(path)])
        elif platform.system() == "Darwin":
            result = subprocess.run(["spctl", "--assess", "--type", "open", "--context", "context:primary-signature", str(path)],
                                    capture_output=True, timeout=30)
            if result.returncode != 0:
                raise WorkspaceError("macOS could not verify the notarized installer.")
            subprocess.Popen(["open", str(path)])
        else:
            raise WorkspaceError("Use the verified release instructions for this platform.")
        return {"started": True}
