import json

import httpx
import pytest

from career_core.workspace import Workspace, WorkspaceError
from career_workspace.model_manager import ModelManager
from career_workspace import user_endpoint


def test_endpoint_requires_explicit_selection_and_keeps_key_local(tmp_path, monkeypatch):
    vault = {}
    received = []
    monkeypatch.setattr(user_endpoint.keyring, "get_password", lambda service, slot: vault.get(slot))
    monkeypatch.setattr(user_endpoint.keyring, "set_password", lambda service, slot, secret: vault.update({slot: secret}))
    monkeypatch.setattr(user_endpoint.keyring, "delete_password", lambda service, slot: vault.pop(slot, None))
    original = httpx.Client

    def response(request):
        payload = json.loads(request.content)
        received.append((request.url.host, request.headers.get("Authorization"), payload))
        content = {"ready": True} if "Fictional compatibility test" in payload["messages"][1]["content"] else {"rewrites": [], "examples": []}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(content)}}]})

    monkeypatch.setattr(user_endpoint.httpx, "Client", lambda **kwargs: original(transport=httpx.MockTransport(response), **kwargs))
    manager = ModelManager(Workspace(tmp_path / "workspace"))
    try:
        assert manager.writer_provider() is None and not received
        config = manager.configure_endpoint(user_endpoint.EndpointConfig(url="https://model.example.invalid/v1", model="fictional-model", api_key="fixture-key"))
        assert config["authenticated"] and "api_key" not in config
        assert manager.preference().backend == "endpoint"
        assert "Fictional compatibility test" in received[0][2]["messages"][1]["content"]
        assert manager.writer_provider(automatic=True) is None
        result, metrics = manager._run(manager.preference(), [{"role": "user", "content": "Fictional role evidence"}, {"role": "user", "content": "Rewrite this."}],
                                       lambda: False, lambda *_: None)
        assert result == {"rewrites": [], "examples": []} and metrics["backend"] == "endpoint"
        assert received[-1][1] == "Bearer fixture-key"
        manager.configure_endpoint(user_endpoint.EndpointConfig(url="https://other.example.invalid/v1", model="fictional-model"))
        assert received[-1][0] == "other.example.invalid" and received[-1][1] is None
        assert not vault
        manager.disconnect_endpoint()
        assert manager.preference().model_id == "none"
    finally:
        manager.close()


@pytest.mark.parametrize("value", ["http://remote.example.invalid/v1", "https://example.invalid:abc/v1",
                                   "https://user@example.invalid/v1", "https://example.invalid/v1?key=secret",
                                   "https://example.invalid/"])
def test_endpoint_rejects_unsafe_or_incomplete_addresses(value):
    with pytest.raises(WorkspaceError):
        user_endpoint.normalize_endpoint(value)
