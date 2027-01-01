"""Explicitly configured, user-operated OpenAI-compatible writing endpoint."""
from __future__ import annotations

from concurrent.futures import CancelledError
from hashlib import sha256
import ipaddress
import json
import time
from urllib.parse import urlsplit, urlunsplit

import httpx
import keyring
from pydantic import Field

from career_core.profile import LocalModel
from career_core.workspace import WorkspaceError
from .model_runtime import RuntimeErrorLocal, structured_output


class EndpointConfig(LocalModel):
    url: str = Field(min_length=1, max_length=600)
    model: str = Field(min_length=1, max_length=200)
    api_key: str = Field(default="", max_length=2000)


def normalize_endpoint(value):
    try:
        parts = urlsplit(value.strip())
        host = parts.hostname or ""
        port = parts.port
    except ValueError as exc:
        raise WorkspaceError("Enter a valid compatible endpoint URL.") from exc
    try:
        loopback = host.lower() == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = False
    if (not host or parts.scheme not in {"http", "https"} or (parts.scheme == "http" and not loopback)
            or parts.username or parts.password or parts.query or parts.fragment or port == 0
            or any(ord(char) < 33 for char in value.strip())):
        raise WorkspaceError("Use a loopback HTTP or HTTPS endpoint you operate. Other hosts require HTTPS, without credentials or a query in the URL.")
    path = parts.path.rstrip("/")
    if not path.endswith("/v1"):
        raise WorkspaceError("Enter the compatible API base URL ending in /v1.")
    return urlunsplit((parts.scheme, parts.netloc, path, "", ""))


class UserEndpoint:
    def __init__(self, workspace):
        self.workspace = workspace
        self.service = "CareerWorkspaceEndpoint-" + sha256(str(workspace.root).encode()).hexdigest()[:20]

    def status(self):
        return self.workspace.setting("user_endpoint", None)

    @staticmethod
    def _slot(url):
        return sha256(url.encode()).hexdigest()[:32]

    def _key(self, config):
        if not config or not config.get("authenticated"):
            return ""
        try:
            key = keyring.get_password(self.service, self._slot(config["url"]))
        except Exception as exc:
            raise WorkspaceError("The endpoint credential vault is unavailable.") from exc
        if not key:
            raise WorkspaceError("The saved endpoint API key is unavailable. Test the connection again.")
        return key

    def configure(self, body):
        url = normalize_endpoint(body.url)
        current = self.status()
        key = body.api_key or (self._key(current) if current and current["url"] == url else "")
        result, _ = self._chat(url, body.model, key, [
            {"role": "system", "content": "Return exactly one JSON object with key ready and boolean true."},
            {"role": "user", "content": "Fictional compatibility test. No applicant data."},
        ], max_tokens=40)
        if result.get("ready") is not True:
            raise WorkspaceError("The endpoint did not pass the structured response check.")
        try:
            if key:
                keyring.set_password(self.service, self._slot(url), key)
        except Exception as exc:
            raise WorkspaceError("An operating system credential vault is required to save this API key.") from exc
        config = {"url": url, "model": body.model, "authenticated": bool(key)}
        try:
            self.workspace.save_setting("user_endpoint", config)
        except Exception:
            if key and (not current or current["url"] != url):
                try:
                    keyring.delete_password(self.service, self._slot(url))
                except Exception:
                    pass
            raise
        if current and current.get("authenticated") and current["url"] != url:
            try:
                keyring.delete_password(self.service, self._slot(current["url"]))
            except Exception:
                # A detached credential cannot be reused for a different host.
                pass
        return config

    def disconnect(self):
        current = self.status()
        if current and current.get("authenticated"):
            try:
                keyring.delete_password(self.service, self._slot(current["url"]))
            except keyring.errors.PasswordDeleteError:
                pass
            except Exception as exc:
                raise WorkspaceError("The operating system credential could not be removed. Retry when the vault is available.") from exc
        self.workspace.save_setting("user_endpoint", None)
        return {"disconnected": True}

    @staticmethod
    def _chat(url, model, key, messages, *, max_tokens, cancelled=lambda: False, progress=lambda count: None):
        started = time.monotonic()
        headers = {"Authorization": "Bearer " + key} if key else {}
        payload = {"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": .15,
                   "stream": True, "response_format": {"type": "json_object"}}
        parts = []
        size = 0
        try:
            with httpx.Client(timeout=httpx.Timeout(25, connect=5), trust_env=False, follow_redirects=False, headers=headers) as client:
                with client.stream("POST", url + "/chat/completions", json=payload) as response:
                    if response.status_code != 200:
                        raise RuntimeErrorLocal(f"The configured endpoint returned HTTP {response.status_code}.")
                    if "application/json" in response.headers.get("content-type", ""):
                        body = bytearray()
                        for chunk in response.iter_bytes():
                            if cancelled():
                                raise CancelledError()
                            body.extend(chunk)
                            if len(body) > 500000 or time.monotonic() - started > 150:
                                raise RuntimeErrorLocal("The endpoint response exceeded its writing limit.")
                        event = json.loads(body)
                        parts = [choice.get("message", {}).get("content", "") for choice in event.get("choices", [])]
                    else:
                        for line in response.iter_lines():
                            if cancelled():
                                raise CancelledError()
                            if time.monotonic() - started > 150:
                                raise RuntimeErrorLocal("The endpoint reached its writing time budget.")
                            if not line.startswith("data:"):
                                continue
                            content = line[5:].strip()
                            if content == "[DONE]":
                                break
                            event = json.loads(content)
                            for choice in event.get("choices", []):
                                text = choice.get("delta", {}).get("content")
                                if isinstance(text, str):
                                    size += len(text)
                                    if size > 500000:
                                        raise RuntimeErrorLocal("The endpoint response exceeded its writing limit.")
                                    parts.append(text)
                                    progress(len(parts))
            if cancelled():
                raise CancelledError()
            return structured_output("".join(parts)), {"backend": "endpoint", "elapsed_seconds": round(time.monotonic()-started, 2)}
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            raise RuntimeErrorLocal("The configured endpoint could not return a usable structured response.") from exc

    def run(self, messages, *, max_tokens, cancelled, progress):
        config = self.status()
        if not config:
            raise WorkspaceError("Test and select your model endpoint in Settings first.")
        return self._chat(config["url"], config["model"], self._key(config), messages,
                          max_tokens=max_tokens, cancelled=cancelled, progress=progress)
