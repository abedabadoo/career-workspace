import hashlib
import importlib.util
import json
from pathlib import Path

import pytest


def test_release_manifest_requires_three_matching_trusted_receipts(tmp_path):
    spec = importlib.util.spec_from_file_location("release_manifest", Path(__file__).parents[1] / "packaging/sign_manifest.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    identity = {"edition": module.EDITION, "version": "9.0.0", "build": "a"*40, "protocol": 1,
                "schema": module.SCHEMA, "catalog_sha256": "b"*64, "app_verified": True}
    for (system, architecture), suffix in module.PLATFORMS.items():
        filename = "CareerWorkspace-9.0.0-" + suffix
        artifact = tmp_path / filename
        artifact.write_bytes(filename.encode())
        receipt = identity | {"system": system, "architecture": architecture, "artifacts": [
            {"filename": filename, "bytes": artifact.stat().st_size,
             "sha256": hashlib.sha256(artifact.read_bytes()).hexdigest(), "native_signed": True}]}
        (tmp_path / (system + architecture + "-build.json")).write_text(json.dumps(receipt))
    result = module.assemble("9.0.0", "v9.0.0", tmp_path, "a"*40)
    assert len(result["assets"]) == 3
    receipt["app_verified"] = False
    (tmp_path / (system + architecture + "-build.json")).write_text(json.dumps(receipt))
    with pytest.raises(ValueError, match="trust mismatch"):
        module.assemble("9.0.0", "v9.0.0", tmp_path, "a"*40)
