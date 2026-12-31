from concurrent.futures import CancelledError
from hashlib import sha256
import zipfile

import httpx
import pytest
from fastapi.testclient import TestClient

from career_core.workspace import Workspace
from career_workspace.model_catalog import catalog, recommend_models
from career_workspace.model_downloads import DownloadError, download_asset, extract_runtime
from career_workspace.model_runtime import structured_output
from career_workspace.model_writer import grade_calibration, CALIBRATION_CASES
from career_workspace.service import create_app


def snapshot(system="Windows", arch="x64", total=32, available=23, cores=8, gpu=12):
    return {"system": system, "architecture": arch, "cpu_name": "Synthetic CPU", "avx2": arch == "x64",
            "physical_cpu_cores": cores, "logical_cpu_threads": cores * 2, "total_memory_gib": total,
            "available_memory_gib": available, "free_disk_gib": 32, "unified_memory": arch == "arm64",
            "gpus": ([{"name": "Synthetic GPU", "dedicated_gib": gpu, "available_gib": gpu - 1,
                       "backend": "vulkan", "memory_type": "dedicated"}] if gpu else [])}


def test_recommendation_hardware_tiers_and_catalog_pins():
    result = recommend_models(snapshot())
    preferred = next(item for item in result["models"] if item["recommended"])
    assert preferred["options"][0]["backend"] == "vulkan"
    assert preferred["id"] == "qwen35-4b-q4"
    assert {"Qwen", "Mistral"} == {item["family"] for item in result["models"]}
    intel = recommend_models(snapshot("Darwin", total=16, available=9, cores=4, gpu=0))
    selected = next(item for item in intel["models"] if item["recommended"])
    assert selected["parameters_b"] <= 4 and selected["options"][0]["backend"] == "cpu"
    assert selected["options"][0]["runtime_id"].startswith("b12189")
    balanced = next(item for item in intel["models"] if item["id"] == "qwen35-4b-q4")
    assert balanced["options"][0]["ram_gib"] >= 4.76
    larger = next(item for item in intel["models"] if item["id"] == "ministral3-8b-q4")
    assert larger["options"][0]["ram_gib"] >= 9.8 and not larger["options"][0]["available_now"]
    light = recommend_models(snapshot("Darwin", total=8, available=5, cores=2, gpu=0))
    assert light["recommended_id"] in {"none", "qwen35-2b-q4"}
    apple = snapshot("Darwin", "arm64", total=16, available=12, cores=8, gpu=0)
    apple["gpus"] = [{"name": "Apple GPU", "dedicated_gib": None, "available_gib": None, "backend": "metal", "memory_type": "unified"}]
    chosen = next(item for item in recommend_models(apple)["models"] if item["recommended"])
    assert chosen["options"][0]["backend"] == "metal" and chosen["options"][0]["vram_gib"] is None
    busy = recommend_models(snapshot(available=3, gpu=0))
    assert busy["recommended_id"] == "none" and busy["when_memory_free_id"]
    assert recommend_models(snapshot("Windows", "arm64", gpu=0))["recommended_id"] == "none"
    for model in catalog()["models"]:
        assert model["revision"] in model["url"] and model["license"] == "apache-2.0"


def fake_asset(content):
    return {"filename": "test-model.gguf", "bytes": len(content), "sha256": sha256(content).hexdigest(),
            "url": "https://huggingface.co/example/pinned/test-model.gguf"}


def test_download_resume_and_corruption(tmp_path):
    content = b"verified fictional model asset"
    asset = fake_asset(content)
    partial = tmp_path / (asset["filename"] + ".part")
    partial.write_bytes(content[:8])

    def resume(request):
        assert request.headers["Range"] == "bytes=8-"
        return httpx.Response(206, headers={"Content-Range": f"bytes 8-{len(content)-1}/{len(content)}"}, content=content[8:])

    with httpx.Client(transport=httpx.MockTransport(resume)) as client:
        final = download_asset(asset, tmp_path, client=client)
    assert final.read_bytes() == content and not partial.exists()
    final.unlink()
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, content=b"x" * len(content)))) as client:
        with pytest.raises(DownloadError, match="SHA-256"):
            download_asset(asset, tmp_path, client=client)
    assert not final.exists() and not partial.exists()
    partial.write_bytes(content[:5])
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, content=content))) as client:
        assert download_asset(asset, tmp_path, client=client).read_bytes() == content
    final.unlink()
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(302, headers={"Location": "http://127.0.0.1:1234/"}))) as client:
        with pytest.raises(DownloadError, match="unsupported address"):
            download_asset(asset, tmp_path, client=client)
        with pytest.raises(CancelledError):
            download_asset(asset, tmp_path, cancelled=lambda: True, client=client)


def test_runtime_archive_rejects_traversal(tmp_path):
    archive = tmp_path / "runtime.zip"
    with zipfile.ZipFile(archive, "w") as stream:
        stream.writestr("../escaped.exe", b"not an executable")
    with pytest.raises(DownloadError, match="unsafe path"):
        extract_runtime(archive, tmp_path / "runtime")
    assert not (tmp_path / "escaped.exe").exists()


def test_calibration_checks_source_metrics_and_unsupported_claims():
    case = CALIBRATION_CASES[0]
    response = {"rewrites": [{"evidence_id": "a", "text": case["source"]}],
                "examples": [{"priority_id": "b", "text": "Validated Terraform deployments with repeatable checks before releasing test environments."}]}
    assert grade_calibration(case, response) == {"evidence_passed": True, "example_passed": True}
    response["rewrites"][0]["text"] = "Built a Python report for 120+ records, reducing work by 40%."
    assert not grade_calibration(case, response)["evidence_passed"]


def test_truncated_model_response_preserves_only_complete_items():
    result = structured_output('{"rewrites":[],"examples":[{"priority_id":"p1","text":"Complete"}, {"priority_id":"p2","text":"unfinished')
    assert result == {"examples": [{"priority_id": "p1", "text": "Complete"}]}


def test_models_api_offline_default_and_no_download_on_inspection(tmp_path, monkeypatch):
    from career_workspace import model_manager
    monkeypatch.setattr(model_manager, "inspect_hardware", lambda path: snapshot())
    monkeypatch.setattr(model_manager, "download_asset", lambda *a, **k: pytest.fail("Inspection must not download a model."))
    workspace = Workspace(tmp_path / "workspace")
    origin = "http://127.0.0.1:48125"
    with TestClient(create_app(workspace, origin, launch_token="model-test-local"), base_url=origin) as client:
        assert client.get("/api/models").status_code == 401
        headers = {"Origin": origin}
        assert client.post("/api/session", headers=headers, json={"launch_token": "model-test-local"}).status_code == 200
        result = client.get("/api/models?inspect=true").json()
        assert result["selection"]["model_id"] == "none" and not result["installed_runtimes"]
        assert client.put("/api/models/selection", headers=headers, json={"model_id": "qwen35-2b-q4", "backend": "cpu"}).status_code == 422
        assert client.put("/api/models/selection", headers=headers, json={"model_id": "none", "backend": "cpu"}).status_code == 200
        assert not (workspace.root / "models").exists()
