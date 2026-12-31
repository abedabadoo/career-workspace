from datetime import timedelta
import threading
import time

from fastapi.testclient import TestClient
import httpx

from career_core.discovery import SourceResult, SourceSpec
from career_core.postings import JobPosting, utc_now
from career_core.profile import ApplicantProfile, EvidenceBullet, ExperienceRole, SearchPreferences
from career_core.workspace import Workspace
from career_workspace.monitor import DiscoveryMonitor
from career_workspace.service import create_app


def _posting(identifier, title, location="Remote - United States"):
    return JobPosting(url=f"https://example.org/jobs/{identifier}", title=title, company="Example Employer", location=location,
                      description="Requirements:\n2 years of relevant experience.\nIAM and SSO.", posted_at=utc_now() - timedelta(days=1))


class Provider:
    def __init__(self, name, calls):
        self.name, self.calls = name, calls

    def search(self, board, *, cancelled, cursor):
        self.calls.append((self.name, board))
        if board == "blocked":
            return SourceResult(board, "blocked", "Provider limited access.", provider=self.name, retry_after_seconds=90,
                                provider_throttled=True)
        jobs = [_posting("1", "IAM Analyst"), _posting("2", "Civil Engineer"), _posting("3", "IAM Analyst", "Remote - United Kingdom")]
        return SourceResult(board, "checked", "Search completed.", provider=self.name, jobs=jobs, checked=len(jobs))


def test_monitor_keeps_relevant_jobs_and_persists_backoff_and_problems(tmp_path):
    ws = Workspace(tmp_path / "public")
    ws.save_profile(ApplicantProfile(roles=[ExperienceRole(title="Identity Analyst", dates="January 2020 – December 2024",
                                                           bullets=[EvidenceBullet(text="Managed IAM and SSO.")])]), expected_revision=0)
    preferences = SearchPreferences(target_titles=["IAM Analyst"], lever_boards=["blocked", "another"], ashby_boards=["valid"])
    ws.save_preferences(preferences)
    calls = []
    monitor = DiscoveryMonitor(ws, client_factory=lambda: httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(500))),
                               provider_factory=lambda client, name: Provider(name, calls))
    outcomes = monitor.run_once([SourceSpec("lever", "blocked"), SourceSpec("lever", "another"), SourceSpec("ashby", "valid")])
    assert calls == [("lever", "blocked"), ("ashby", "valid")]
    assert [item["status"] for item in outcomes] == ["blocked", "waiting", "checked"]
    assert outcomes[-1]["new"] == 1 and outcomes[-1]["filtered"] == 2
    assert len(ws.jobs()) == 1 and ws.jobs()[0]["title"] == "IAM Analyst"
    assert monitor.snapshot()["problem_count"] == 1
    assert ws.resolve_source_problems() == 1 and monitor.snapshot()["problem_count"] == 0
    restarted = DiscoveryMonitor(Workspace(ws.root), provider_factory=lambda client, name: Provider(name, calls))
    assert restarted.snapshot()["sources"][1]["retry_at"]


def test_search_and_link_actions_are_independent(tmp_path, monkeypatch):
    ws = Workspace(tmp_path / "public")
    ws.save_preferences(SearchPreferences(ashby_boards=["example"]))
    job_id, _ = ws.put_job(_posting("saved", "IAM Analyst"))
    entered, release = threading.Event(), threading.Event()

    def reply(request):
        assert request.url.host == "api.ashbyhq.com"
        entered.set()
        release.wait(5)
        return httpx.Response(200, json={"jobs": []})

    monkeypatch.setattr(DiscoveryMonitor, "_client", lambda self: httpx.Client(transport=httpx.MockTransport(reply)))
    opened = []
    monkeypatch.setattr("career_workspace.service.webbrowser.open_new_tab", lambda url: opened.append(url) or True)
    origin = "http://127.0.0.1:48124"
    app = create_app(ws, origin, launch_token="fictional-test-token")
    with TestClient(app, base_url=origin) as client:
        origin_header = {"Origin": origin}
        assert client.post("/api/session", headers=origin_header, json={"launch_token": "fictional-test-token"}).status_code == 200
        assert client.post("/api/search", headers=origin_header).json()["accepted"]
        try:
            assert entered.wait(3)
            assert client.get("/api/search/status").json()["running"]
            assert client.post(f"/api/jobs/{job_id}/open", headers=origin_header).status_code == 200
            assert opened == ["https://example.org/jobs/saved"]
            assert client.post(f"/api/jobs/{job_id}/state", headers=origin_header, json={"state": "applied"}).status_code == 200
            assert client.get(f"/api/jobs/{job_id}/fit").status_code == 200
            assert not client.post("/api/search", headers=origin_header).json()["accepted"]
        finally:
            release.set()
        deadline = time.monotonic() + 3
        while client.get("/api/search/status").json()["running"] and time.monotonic() < deadline:
            time.sleep(0.02)
        assert not client.get("/api/search/status").json()["running"]
        assert ws.job(job_id)["state"] == "applied"


def test_cancelled_ingestion_does_not_advance_a_lever_cursor(tmp_path):
    ws = Workspace(tmp_path / "public")
    ws.save_preferences(SearchPreferences(lever_boards=["example"]))

    class CancelledProvider:
        def search(self, board, *, cancelled, cursor):
            monitor.cancel()
            return SourceResult(board, "cancelled", "Paused", provider="lever", checked=1,
                                jobs=[_posting("partially-read", "IAM Analyst")], next_cursor=500)

    monitor = DiscoveryMonitor(ws, client_factory=lambda: httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(500))),
                               provider_factory=lambda client, name: CancelledProvider())
    result = monitor.run_once([SourceSpec("lever", "example")])[0]
    assert result["cursor"] == 0 and result["status"] == "cancelled"
    assert not ws.jobs()
