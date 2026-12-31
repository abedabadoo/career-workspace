"""Authenticate the complete set of independently verified native installers."""
import argparse
import base64
from hashlib import file_digest
import json
from pathlib import Path
import re

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from career_core.workspace import EDITION, SCHEMA
from career_workspace.updates import REPOSITORY, TRUST, version_key

PLATFORMS = {("Windows", "x64"): "windows-x64-setup.exe", ("Darwin", "x64"): "macos-x64.dmg",
             ("Darwin", "arm64"): "macos-arm64.dmg"}


def assemble(version, tag, directory, build):
    version_key(version)
    if tag != "v" + version or not re.fullmatch(r"[0-9a-f]{40}", build):
        raise ValueError("Invalid release tag or source revision.")
    assets = {}
    identity = None
    for receipt in directory.glob("*-build.json"):
        data = json.loads(receipt.read_text(encoding="utf-8"))
        current = {k: data[k] for k in ("edition", "version", "build", "protocol", "schema", "catalog_sha256")}
        if (current["edition"] != EDITION or current["version"] != version or current["build"] != build
                or current["protocol"] != 1 or current["schema"] != SCHEMA
                or not re.fullmatch(r"[0-9a-f]{64}", current["catalog_sha256"])
                or identity is not None and current != identity or data.get("app_verified") is not True):
            raise ValueError("Native receipt identity or trust mismatch.")
        identity = current
        platform = (data["system"], data["architecture"])
        if platform not in PLATFORMS or platform in assets:
            raise ValueError("Unexpected or duplicate native platform receipt.")
        filename = f"CareerWorkspace-{version}-{PLATFORMS[platform]}"
        matches = [item for item in data["artifacts"] if item["filename"] == filename]
        if len(matches) != 1 or matches[0].get("native_signed") is not True:
            raise ValueError("Missing trusted native installer.")
        item = matches[0]
        path = directory / filename
        if not path.is_file() or path.is_symlink() or path.stat().st_size != item["bytes"] or item["bytes"] <= 0:
            raise ValueError("Native artifact size or path mismatch.")
        with path.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != item["sha256"]:
                raise ValueError("Native artifact digest mismatch.")
        assets[platform] = item | {"system": platform[0], "architecture": platform[1],
            "url": f"https://github.com/{REPOSITORY}/releases/download/{tag}/{filename}"}
    if assets.keys() != PLATFORMS.keys():
        raise ValueError("All three trusted native installers are required.")
    return identity | {"repository": REPOSITORY, "tag": tag, "assets": [assets[key] for key in sorted(assets)]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--build", required=True)
    parser.add_argument("--artifacts", required=True, type=Path)
    parser.add_argument("--signing-key", required=True, type=Path)
    args = parser.parse_args()
    data = assemble(args.version, args.tag, args.artifacts, args.build)
    key = serialization.load_pem_private_key(args.signing_key.read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey) or key.public_key().public_bytes_raw() != base64.b64decode(TRUST["ed25519_public"]):
        raise SystemExit("The signing key does not match the pinned application trust key.")
    raw = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    (args.artifacts / "manifest.json").write_bytes(raw)
    (args.artifacts / "manifest.sig").write_bytes(base64.b64encode(key.sign(raw)))


if __name__ == "__main__":
    main()
