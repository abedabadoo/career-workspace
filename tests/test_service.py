import socket

from fastapi.testclient import TestClient

from career_core.workspace import Workspace
from career_workspace.service import create_app


ORIGIN = "http://127.0.0.1:48123"


def test_local_session_and_end_to_end_core(tmp_path, monkeypatch):
    original_connect = socket.socket.connect
    original_resolve = socket.getaddrinfo

    def local_connect(sock, address):
        if isinstance(address, tuple):
            assert address[0] in {"127.0.0.1", "::1"}, "Unexpected outbound connection"
        return original_connect(sock, address)

    def local_resolve(host, *args, **kwargs):
        assert host in {None, "localhost", "127.0.0.1", "::1"}, "Unexpected outbound DNS lookup"
        return original_resolve(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", local_connect)
    monkeypatch.setattr(socket, "getaddrinfo", local_resolve)
    ws = Workspace(tmp_path / "public")
    app = create_app(ws, ORIGIN, launch_token="local-test-launch-token")
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.get("/api/health").json()["edition"] == "career-workspace-public"
        assert client.get("/api/state").status_code == 401
        assert client.post("/api/session", headers={"Origin": "https://example.org"},
                           json={"launch_token": "local-test-launch-token"}).status_code == 403
        assert client.post("/api/session", headers={"Origin": ORIGIN},
                           json={"launch_token": "bad"}).status_code == 401
        assert client.post("/api/session", headers={"Origin": ORIGIN},
                           json={"launch_token": "local-test-launch-token"}).status_code == 200
        assert client.get("/api/state").json()["profile"]["name"] == ""
        assert client.put("/api/profile", json={"expected_revision": 0, "profile": {"name": "Jordan Morgan"}}).status_code == 403
        saved = client.put("/api/profile", headers={"Origin": ORIGIN},
                           json={"expected_revision": 0, "profile": {"name": "Jordan Morgan", "skills": ["SQL"]}})
        assert saved.status_code == 200
        exported = client.get("/api/profile/export")
        assert exported.is_success and exported.json()["name"] == "Jordan Morgan"
        inspected = client.post("/api/profile/inspect?filename=profile.json", headers={"Origin": ORIGIN},
                                content=exported.content)
        assert inspected.is_success and inspected.json()["profile"]["skills"] == ["SQL"]
        assert client.get("/api/state").json()["revision"] == 1
        job = client.post("/api/jobs", headers={"Origin": ORIGIN},
                          json={"url": "https://example.org/jobs/1", "company": "Fictional", "title": "Analyst"})
        assert job.status_code == 200
        job_id = job.json()["id"]
        version = client.post("/api/resumes", headers={"Origin": ORIGIN},
                              json={"expected_revision": 1, "job_id": job_id}).json()
        assert client.get(f"/api/documents/{version['id']}/pdf").content.startswith(b"%PDF")
        assert client.post(f"/api/jobs/{job_id}/state", headers={"Origin": ORIGIN},
                           json={"state": "applied"}).status_code == 200
        assert client.get("/api/state").json()["jobs"][0]["state"] == "applied"
        assert client.get("/api/state", headers={"Host": "evil.example"}).status_code == 403
        assert client.get("/api/state", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403


def test_framework_telemetry_disabled_even_with_inherited_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("FASTAPI_OTEL_AUTO_CONFIGURE", "true")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "https://example.invalid")
    app = create_app(Workspace(tmp_path / "public"), ORIGIN, launch_token="initial-test-token")
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.get("/api/health").status_code == 200
    config = app._telemetry
    assert all(config[name] is False for name in ("tracing", "metrics", "logs", "operation_spans", "auto_configure"))


def test_window_fallback_renews_the_session(tmp_path):
    app = create_app(Workspace(tmp_path / "public"), ORIGIN, launch_token="first-launch")
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.post("/api/session", headers={"Origin": ORIGIN}, json={"launch_token": "first-launch"}).is_success
        assert client.get("/api/state").is_success
        new_token = app.state.renew_launch()
        assert client.get("/api/state").status_code == 401
        assert client.post("/api/session", headers={"Origin": ORIGIN}, json={"launch_token": new_token}).is_success
        assert client.get("/api/state").is_success
