"""Opt-in read-only job alert ingestion through local OAuth or EML files."""
from __future__ import annotations

import base64
from email import policy
from email.parser import BytesParser
from hashlib import sha256
from html.parser import HTMLParser
import json
import re
import secrets
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit
import webbrowser

import httpx
import keyring

from career_core.discovery import provider_for
from career_core.identity import provider_identity
from career_core.postings import JobPosting, canonical_url, public_posting_url
from career_core.workspace import WorkspaceError


PROVIDERS = {
    "gmail": {"authorize": "https://accounts.google.com/o/oauth2/v2/auth", "token": "https://oauth2.googleapis.com/token",
              "scope": "https://www.googleapis.com/auth/gmail.readonly"},
    "outlook": {"authorize": "https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
                "token": "https://login.microsoftonline.com/common/oauth2/v2.0/token",
                "scope": "offline_access https://graph.microsoft.com/Mail.Read"},
}


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.active = None

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.active = [dict(attrs).get("href", ""), ""]

    def handle_data(self, data):
        if self.active is not None:
            self.active[1] += data

    def handle_endtag(self, tag):
        if tag == "a" and self.active:
            self.links.append(tuple(self.active))
            self.active = None


def email_links(text: str):
    parser = Links()
    parser.feed(text)
    links = parser.links + [(url, "") for url in re.findall(r'https?://[^\s<>"\']+', text)]
    seen = {}
    for raw, label in links:
        raw = raw.rstrip(".,);]")
        for _ in range(2):
            try:
                url = public_posting_url(raw)
            except ValueError:
                break
            identity = provider_identity({"url": url})
            if identity or re.search(r"/(?:job|jobs|careers|posting|requisition|vacanc)", urlsplit(url).path, re.I):
                canonical = canonical_url(url)
                seen.setdefault(canonical, {"url": url, "label": re.sub(r"\s+", " ", label).strip()[:250], "identity": identity})
                break
            query = parse_qs(urlsplit(url).query)
            redirect = next((query[key][0] for key in ("url", "target", "redirect", "jobUrl", "destination") if key in query), None)
            if not redirect or redirect == raw:
                break
            raw = redirect
    return list(seen.values())[:80]


def parse_eml(content: bytes):
    if len(content) > 8 * 1024 * 1024:
        raise WorkspaceError("Choose an EML file under 8 MiB.")
    message = BytesParser(policy=policy.default).parsebytes(content)
    bodies = []
    for part in message.walk():
        if part.get_content_type() in {"text/plain", "text/html"} and part.get_content_disposition() != "attachment":
            try:
                bodies.append(part.get_content())
            except (LookupError, ValueError, TypeError):
                pass
    return email_links("\n".join(str(item) for item in bodies))


class MailService:
    def __init__(self, workspace, origin):
        self.workspace = workspace
        self.origin = origin
        self.service = "CareerWorkspacePublic-" + sha256(str(workspace.root).encode()).hexdigest()[:20]
        self.lock = threading.Lock()
        self.pending = {}

    def _credentials(self, provider):
        if provider not in PROVIDERS:
            raise WorkspaceError("Choose Gmail or Outlook.")
        try:
            value = keyring.get_password(self.service, provider)
            return json.loads(value) if value else None
        except Exception as exc:
            raise WorkspaceError("An operating system credential vault is required to connect email.") from exc

    def status(self):
        result = {}
        for provider in PROVIDERS:
            try:
                result[provider] = {"connected": bool(self._credentials(provider)), "vault_available": True}
            except WorkspaceError:
                result[provider] = {"connected": False, "vault_available": False}
        return result

    @property
    def redirect(self):
        return self.origin + "/api/mail/oauth/callback"

    def connect(self, provider, client_id, client_secret=""):
        self._credentials(provider)
        config = PROVIDERS[provider]
        verifier = secrets.token_urlsafe(64)
        state = secrets.token_urlsafe(32)
        challenge = base64.urlsafe_b64encode(sha256(verifier.encode()).digest()).decode().rstrip("=")
        with self.lock:
            self.pending = {key: value for key, value in self.pending.items() if value["expires"] > time.monotonic()}
            self.pending[state] = {"provider": provider, "client_id": client_id, "client_secret": client_secret, "verifier": verifier, "expires": time.monotonic()+300}
        params = {"client_id": client_id, "redirect_uri": self.redirect, "response_type": "code", "scope": config["scope"],
                  "state": state, "code_challenge": challenge, "code_challenge_method": "S256"}
        if provider == "gmail":
            params.update(access_type="offline", prompt="consent")
        webbrowser.open(config["authorize"] + "?" + urlencode(params))
        return {"started": True, "redirect": self.redirect}

    def callback(self, state, code):
        with self.lock:
            pending = self.pending.pop(state, None)
        if not pending or pending["expires"] < time.monotonic() or not code:
            raise WorkspaceError("This email authorization expired or was cancelled.")
        provider = pending["provider"]
        params = {"client_id": pending["client_id"], "code": code, "grant_type": "authorization_code",
                  "redirect_uri": self.redirect, "code_verifier": pending["verifier"]}
        if pending["client_secret"]:
            params["client_secret"] = pending["client_secret"]
        with httpx.Client(timeout=20, trust_env=False) as client:
            result = client.post(PROVIDERS[provider]["token"], data=params)
            if result.status_code != 200:
                raise WorkspaceError("The provider could not complete authorization. Check the app registration and account consent.")
            token = result.json()
        if not token.get("access_token") or not token.get("refresh_token"):
            raise WorkspaceError("The provider did not grant a renewable read-only connection.")
        record = {"client_id": pending["client_id"], "client_secret": pending["client_secret"], "token": token,
                  "expires": time.time() + int(token.get("expires_in", 3600))}
        keyring.set_password(self.service, provider, json.dumps(record))

    def disconnect(self, provider):
        record = self._credentials(provider)
        if record:
            keyring.delete_password(self.service, provider)
        return {"disconnected": True}

    def _access(self, provider):
        record = self._credentials(provider)
        if not record:
            raise WorkspaceError("Connect the selected mail account first.")
        if record["expires"] > time.time()+60:
            return record["token"]["access_token"]
        params = {"client_id": record["client_id"], "grant_type": "refresh_token", "refresh_token": record["token"]["refresh_token"]}
        if record["client_secret"]:
            params["client_secret"] = record["client_secret"]
        with httpx.Client(timeout=20, trust_env=False) as client:
            response = client.post(PROVIDERS[provider]["token"], data=params)
            if response.status_code != 200:
                raise WorkspaceError("The email connection expired. Reconnect the account.")
            token = response.json()
        record["token"].update(token)
        record["expires"] = time.time() + int(token.get("expires_in", 3600))
        keyring.set_password(self.service, provider, json.dumps(record))
        return record["token"]["access_token"]

    def search(self, provider):
        token = self._access(provider)
        links = []
        with httpx.Client(headers={"Authorization": "Bearer " + token}, timeout=15, trust_env=False) as client:
            if provider == "gmail":
                base = "https://gmail.googleapis.com/gmail/v1/" + "/".join(("users", "me", "messages"))
                query = 'newer_than:7d {subject:"job alert" subject:"jobs for you" subject:"new jobs" subject:"job matches"}'
                response = client.get(base, params={"q": query, "maxResults": 20})
                if response.status_code != 200:
                    raise WorkspaceError("Gmail could not read the selected job alerts.")
                for item in response.json().get("messages", [])[:20]:
                    message = client.get(base + "/" + item["id"], params={"format": "raw"})
                    if message.status_code == 200:
                        encoded = message.json().get("raw", "")
                        links.extend(parse_eml(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))))
            else:
                base = "https://graph.microsoft.com/v1.0/me"
                response = client.get(base + "/mailFolders/inbox/messages", params={
                    "$top": 75, "$select": "id,subject,receivedDateTime", "$orderby": "receivedDateTime desc"})
                if response.status_code != 200:
                    raise WorkspaceError("Outlook could not read the selected inbox.")
                for item in response.json().get("value", []):
                    if re.search(r"job alert|jobs for you|new jobs|job matches|job recommendation", item.get("subject", ""), re.I):
                        message = client.get(base + "/messages/" + item["id"], params={"$select": "body"})
                        if message.status_code == 200:
                            links.extend(email_links(message.json().get("body", {}).get("content", "")))
        return self.ingest(links)

    def ingest(self, links):
        unique = {canonical_url(item["url"]): item for item in links}
        boards = {}
        for item in unique.values():
            identity = item.get("identity")
            if identity and identity.startswith(("greenhouse:", "lever:", "ashby:")):
                provider, board, _ = identity.split(":", 2)
                if provider == "lever" and urlsplit(item["url"]).hostname == "jobs.eu.lever.co":
                    provider = "lever-eu"
                boards.setdefault((provider, board), [])
                boards[(provider, board)].append(item)
        saved = 0
        unresolved = []
        verified = set()
        with httpx.Client(timeout=12, trust_env=False, follow_redirects=False) as client:
            for (provider, board), items in list(boards.items())[:12]:
                result = provider_for(client, provider).search(board)
                matches = {job.provider_id: job for job in result.jobs}
                for item in items:
                    job = matches.get(item["identity"])
                    if job:
                        if provider == "greenhouse" and job.posted_at is None:
                            try:
                                job = provider_for(client, provider).verify_date(job)
                            except Exception:
                                pass
                        _, created = self.workspace.put_job(job)
                        saved += int(created)
                        verified.add(canonical_url(item["url"]))
        for url, item in unique.items():
            if url not in verified:
                unresolved.append({"url": item["url"], "label": item["label"] or "Review posting link"})
        result = {"links": len(unique), "new": saved, "verified": len(verified), "unresolved": unresolved[:100]}
        self.workspace.save_setting("mail_last_result", result)
        return result
