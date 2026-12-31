import base64
import json
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from career_core.workspace import Workspace, WorkspaceError
from career_workspace import mail
from career_workspace.service import create_app


def test_provider_redirect_pkce_and_disconnect(tmp_path, monkeypatch):
    vault = {}
    opened = []
    monkeypatch.setattr(mail.keyring, "get_password", lambda service, user: vault.get(user))
    monkeypatch.setattr(mail.keyring, "set_password", lambda service, user, value: vault.update({user: value}))
    monkeypatch.setattr(mail.keyring, "delete_password", lambda service, user: vault.pop(user))
    monkeypatch.setattr(mail.webbrowser, "open", opened.append)
    original_client = httpx.Client
    requests = []

    def token(request):
        requests.append(parse_qs(request.content.decode()))
        return httpx.Response(200, json={"access_token": "test-access", "refresh_token": "test-refresh",
                                          "token_type": "Bearer", "scope": "Mail.Read", "expires_in": 3600})

    connector = mail.MailService(Workspace(tmp_path / "workspace"), "http://127.0.0.1:48123")
    with monkeypatch.context() as patch:
        patch.setattr(mail.httpx, "Client", lambda **kwargs: original_client(transport=httpx.MockTransport(token), **kwargs))
        connector.connect("outlook", "fictional-client")
        query = parse_qs(urlsplit(opened[-1]).query)
        assert query["redirect_uri"] == ["http://localhost:48123/api/mail/oauth/callback"]
        assert query["code_challenge_method"] == ["S256"]
        state = query["state"][0]
        connector.callback(state, "code", "localhost:48123")
        assert requests[0]["redirect_uri"] == query["redirect_uri"]
        assert requests[0]["code_verifier"]
        assert connector.status()["outlook"]["connected"]
        with pytest.raises(WorkspaceError):
            connector.callback(state, "code", "localhost:48123")
        connector.connect("outlook", "fictional-client")
        pending = parse_qs(urlsplit(opened[-1]).query)["state"][0]
        connector.disconnect("outlook")
        with pytest.raises(WorkspaceError):
            connector.callback(pending, "code", "localhost:48123")
        assert not vault


def test_callback_host_is_restricted(tmp_path):
    origin = "http://127.0.0.1:48123"
    with TestClient(create_app(Workspace(tmp_path / "workspace"), origin, launch_token="fixture-token"), base_url=origin) as client:
        assert client.get("/api/health", headers={"Host": "localhost:48123"}).status_code == 403
        callback = client.get("/api/mail/oauth/callback?state=invalid&code=invalid", headers={"Host": "localhost:48123"})
        assert callback.status_code != 403 and not callback.is_success


def test_gmail_reads_only_inline_text():
    def encoded(value):
        return base64.urlsafe_b64encode(value.encode()).decode()
    payload = {"parts": [
        {"mimeType": "text/html", "body": {"data": encoded('<a href="https://job-boards.greenhouse.io/example/jobs/123">Job</a>')}},
        {"mimeType": "text/plain", "filename": "attachment.txt", "body": {"data": encoded("https://job-boards.greenhouse.io/example/jobs/456")}},
    ]}
    assert [item["identity"] for item in mail.gmail_links(payload)] == ["greenhouse:example:123"]
