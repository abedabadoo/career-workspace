from io import BytesIO
from pathlib import Path
import base64
import json

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
import pdfplumber
import pytest

from career_core.profile import ApplicantProfile
from career_core.postings import JobPosting
from career_core.workspace import Workspace, WorkspaceError
from career_workspace.cover import CoverEdit, CoverRequest, CoverRewrite, CoverSave, CoverStore
from career_workspace.mail import email_links, parse_eml
from career_workspace.portability import FolderSync, export_archive, read_archive, restore_archive
from career_workspace.service import create_app
from career_workspace import updates


def sample_job():
    return JobPosting(company="Example Cooperative", title="Operations Associate", url="https://example.invalid/jobs/42",
                      description="Requirements:\n- Maintain accurate records and assist customers.")


def test_sparse_cover_letter_and_encrypted_portability(tmp_path):
    original = Workspace(tmp_path / "original")
    original.save_profile(ApplicantProfile(name="Jordan Morgan"), expected_revision=0)
    job_id, _ = original.put_job(sample_job())
    original.set_job_state(job_id, "applied")
    covers = CoverStore(original)
    draft = covers.create(CoverRequest(job_id=job_id))
    assert draft["preview"]["ready"], draft["preview"]
    assert covers.create(CoverRequest(job_id=job_id))["id"] == draft["id"]
    assert covers.image(draft["id"], draft["revision"]).startswith(b"\x89PNG")
    with pytest.raises(WorkspaceError):
        covers.save(draft["id"], CoverSave(revision=1))
    record = covers.save(draft["id"], CoverSave(revision=1, confirmed=True))
    assert record["kind"] == "cover_letter"
    source = original.document_path(record["id"])
    with pdfplumber.open(source) as pdf:
        assert "Operations Associate" in pdf.pages[0].extract_text()
    payload = export_archive(original, {"profile", "applications", "documents"}, "fictional-password")
    assert b"Jordan" not in payload
    with pytest.raises(WorkspaceError):
        read_archive(payload, "incorrect")
    manifest, files = read_archive(payload, "fictional-password")
    restored = Workspace(tmp_path / "restored")
    restore_archive(restored, manifest, files, {"profile", "applications", "documents"}, 0)
    assert restored.profile()[0].name == "Jordan Morgan"
    assert restored.jobs()[0]["state"] == "applied"
    assert restored.document_path(record["id"]).read_bytes() == source.read_bytes()
    restore_archive(restored, manifest, files, {"applications", "documents"}, 1)
    assert len(restored.documents()) == 1


def test_cover_local_rewrite_is_explicit_and_keeps_prior_version(tmp_path):
    from types import SimpleNamespace
    workspace = Workspace(tmp_path / "workspace")
    workspace.save_profile(ApplicantProfile(name="Jordan Morgan"), expected_revision=0)
    job_id, _ = workspace.put_job(sample_job())
    covers = CoverStore(workspace)
    draft = covers.create(CoverRequest(job_id=job_id))
    original = covers.save(draft["id"], CoverSave(revision=1, confirmed=True))
    class MockWriter:
        def preference(self):
            return SimpleNamespace(model_id="fictional-model")
        def _run(self, *args, **kwargs):
            return {"letter": "Dear Hiring Team,\n\nI am interested in the Operations Associate position and welcome the opportunity to discuss the role.\n\nSincerely,\nJordan Morgan"}, {}
    rewritten = covers.rewrite(draft["id"], CoverRewrite(revision=1, text=draft["text"], instructions="Keep it concise."), MockWriter())
    assert rewritten["revision"] == 2 and rewritten["preview"]["ready"]
    assert workspace.document_path(original["id"]).is_file()
    assert len(workspace.documents()) == 1


def test_two_device_applied_and_undo_state_converge(tmp_path):
    first, second = Workspace(tmp_path / "first"), Workspace(tmp_path / "second")
    folder = tmp_path / "private-folder"
    folder.mkdir()
    a, b = FolderSync(first), FolderSync(second)
    a.configure(str(folder), True)
    b.configure(str(folder), True)
    identifier, _ = first.put_job(sample_job())
    first.set_job_state(identifier, "applied")
    a.sync()
    b.sync()
    assert second.jobs()[0]["state"] == "applied"
    second.set_job_state(second.jobs()[0]["id"], "opportunity")
    b.sync()
    a.sync()
    assert first.jobs()[0]["state"] == "opportunity"
    assert a.sync()["received"] == 0
    first.save_profile(ApplicantProfile(name="Jordan Morgan"), expected_revision=0)
    a.configure(str(folder), True, share_profile=True)
    a.sync()
    offered = b.sync()["shared_candidates"]
    assert offered and offered[0]["scopes"] == ["profile"]
    assert second.profile()[0].name == ""
    b.adopt(offered[0]["device"], {"profile"}, 0)
    assert second.profile()[0].name == "Jordan Morgan"


def test_email_extracts_exact_links_and_ignores_non_job_links():
    source = b"Subject: Job alert\r\nContent-Type: text/html\r\n\r\n<a href='https://job-boards.greenhouse.io/example/jobs/123?utm_source=email'>Engineer</a><a href='https://example.invalid/unsubscribe'>Unsubscribe</a>"
    result = parse_eml(source)
    assert len(result) == 1 and result[0]["identity"] == "greenhouse:example:123"


def test_companion_pair_capture_and_revoke(tmp_path):
    origin = "http://127.0.0.1:48129"
    identity = "a" * 32
    headers = {"Origin": "chrome-extension://" + identity, "X-Extension-Id": identity}
    with TestClient(create_app(Workspace(tmp_path / "workspace"), origin, launch_token="test-pair"), base_url=origin) as client:
        assert client.post("/api/session", headers={"Origin": origin}, json={"launch_token": "test-pair"}).is_success
        pairing = client.post("/api/companion/pair", headers={"Origin": origin}).json()
        paired = client.post("/api/companion/extension/pair", headers=headers, json={"code": pairing["code"], "extension": identity})
        assert paired.is_success, paired.text
        headers["Authorization"] = "Bearer " + paired.json()["token"]
        body = {"url": sample_job().url, "title": sample_job().title, "company": sample_job().company, "applied": True}
        assert client.post("/api/companion/extension/capture", headers=headers, json=body).is_success
        assert client.get("/api/state").json()["jobs"][0]["state"] == "applied"
        assert client.post("/api/companion/revoke", headers={"Origin": origin}).is_success
        assert client.post("/api/companion/extension/capture", headers=headers, json=body).status_code == 401


def test_release_manifest_signature_and_platform_gate(monkeypatch):
    key = Ed25519PrivateKey.generate()
    public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    monkeypatch.setitem(updates.TRUST, "ed25519_public", base64.b64encode(public).decode())
    filename = "RoleTenon-9.0.0-windows-x64-setup.exe"
    asset = {"system": "Windows", "architecture": "x64", "filename": filename, "bytes": 100,
             "sha256": "a"*64, "native_signed": True, "url": f"https://github.com/{updates.REPOSITORY}/releases/download/v9.0.0/{filename}"}
    data = {"edition": "career-workspace-public", "repository": updates.REPOSITORY, "version": "9.0.0",
            "tag": "v9.0.0", "protocol": 1, "schema": 3, "build": "a"*40, "catalog_sha256": "b"*64, "assets": [asset]}
    value = json.dumps(data).encode()
    signature = base64.b64encode(key.sign(value))
    assert updates.verified_manifest(value, signature, system="Windows", arch="x64")["version"] == "9.0.0"
    assert updates.verified_manifest(value, signature, system="Darwin", arch="arm64") is None
    with pytest.raises(WorkspaceError):
        updates.verified_manifest(value+b" ", signature, system="Windows", arch="x64")
    with pytest.raises(WorkspaceError):
        updates.verified_manifest(value, signature, system="Windows", arch="x64", release_tag="v9.0.1")
    asset["native_signed"] = "true"
    value = json.dumps(data).encode()
    assert updates.verified_manifest(value, base64.b64encode(key.sign(value)), system="Windows", arch="x64") is None


def test_update_checkpoint_contains_profile(tmp_path):
    workspace = Workspace(tmp_path / "workspace")
    workspace.save_profile(ApplicantProfile(name="Jordan Morgan"), expected_revision=0)
    checkpoint = updates.Updater(workspace).checkpoint({"version": "9.0.0"})
    import sqlite3
    with sqlite3.connect(checkpoint) as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    workspace.save_profile(ApplicantProfile(name="Casey Rivers"), expected_revision=1)
    assert b"Jordan Morgan" in checkpoint.read_bytes()
    retained = updates.Updater(workspace).restore_checkpoint(checkpoint.name)
    assert workspace.profile()[0].name == "Jordan Morgan"
    assert b"Casey Rivers" in retained.read_bytes()


def test_unsigned_update_is_manual_only(tmp_path, monkeypatch):
    monkeypatch.setattr(updates.platform, "system", lambda: "Windows")
    monkeypatch.setattr(updates, "architecture", lambda _: "x64")
    tag = "v9.0.0"
    filename = "RoleTenon-9.0.0-windows-x64-setup.exe"
    prefix = f"https://github.com/{updates.REPOSITORY}/releases/download/{tag}/"
    release = {"tag_name": tag, "assets": [{"name": filename, "browser_download_url": prefix + filename}]}

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return [release]

    class Client:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def get(self, url, **kwargs):
            assert url == f"https://api.github.com/repos/{updates.REPOSITORY}/releases"
            return Response()

    monkeypatch.setattr(updates.httpx, "Client", Client)
    workspace = Workspace(tmp_path / "workspace")
    updater = updates.Updater(workspace)
    result = updater.check()
    assert result["available"] is False
    assert result["manual_url"] == f"https://github.com/{updates.REPOSITORY}/releases/tag/{tag}"
    assert workspace.setting("verified_update", None) is None
    with pytest.raises(WorkspaceError, match="No newer verified installer"):
        updater.install("9.0.0", "a" * 64)
    release["assets"][0]["browser_download_url"] = "https://example.invalid/setup.exe"
    assert "manual_url" not in updater.check()
    release["assets"][0]["browser_download_url"] = prefix + filename
    release["assets"].append({"name": "manifest.json", "browser_download_url": prefix + "manifest.json"})
    assert "manual_url" not in updater.check()
