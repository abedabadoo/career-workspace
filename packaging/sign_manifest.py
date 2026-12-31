"""Sign the combined native release manifest after native trust checks."""
import argparse
import base64
from hashlib import sha256
import json
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from career_core.workspace import EDITION
from career_workspace.updates import REPOSITORY

parser = argparse.ArgumentParser()
parser.add_argument("--version", required=True)
parser.add_argument("--tag", required=True)
parser.add_argument("--artifacts", required=True, type=Path)
parser.add_argument("--signing-key", required=True, type=Path)
args = parser.parse_args()
assets = []
for receipt in args.artifacts.glob("*-build.json"):
    data = json.loads(receipt.read_text())
    if data["edition"] != EDITION or data["version"] != args.version:
        raise SystemExit("Release identity mismatch.")
    for item in data["artifacts"]:
        if not item["native_signed"] or not item["filename"].endswith((".exe", ".dmg")):
            continue
        path = args.artifacts / item["filename"]
        if not path.is_file() or sha256(path.read_bytes()).hexdigest() != item["sha256"] or path.stat().st_size != item["bytes"]:
            raise SystemExit("Native artifact integrity mismatch.")
        assets.append(item | {"system":data["system"],"architecture":data["architecture"],
                              "url":f"https://github.com/{REPOSITORY}/releases/download/{args.tag}/{path.name}"})
if {(item["system"], item["architecture"]) for item in assets} != {("Windows","x64"),("Darwin","x64"),("Darwin","arm64")}:
    raise SystemExit("All three trusted native installers are required for a signed distribution.")
raw = json.dumps({"edition":EDITION,"repository":REPOSITORY,"version":args.version,"tag":args.tag,"assets":assets},sort_keys=True,separators=(",",":")).encode()
key = serialization.load_pem_private_key(args.signing_key.read_bytes(), password=None)
(args.artifacts/"manifest.json").write_bytes(raw)
(args.artifacts/"manifest.sig").write_bytes(base64.b64encode(key.sign(raw)))
