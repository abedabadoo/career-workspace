import httpx
import pytest

from career_core.discovery import GreenhouseProvider
from career_core.postings import JobPosting, requirements


def test_greenhouse_dates_identity_and_content():
    def reply(request):
        assert request.url.host == "boards-api.greenhouse.io"
        assert request.url.path == "/v1/boards/fictional/jobs"
        return httpx.Response(200, json={"jobs": [
            {"id": 11, "title": "Cloud Engineer", "company_name": "Fictional Cloud",
             "absolute_url": "https://job-boards.greenhouse.io/fictional/jobs/11",
             "updated_at": "2026-01-01T00:00:00Z", "content": "&lt;p&gt;Maintain cloud infrastructure.&lt;/p&gt;",
             "location": {"name": "Remote"}},
            {"id": 12, "title": "Analyst", "company_name": "Fictional Cloud",
             "absolute_url": "https://job-boards.greenhouse.io/fictional/jobs/12",
             "first_published": "2026-01-01T00:00:00Z",
             "content": "<p>Investigate security alerts.</p>"},
        ]})
    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        result = GreenhouseProvider(client).search("fictional")
    assert result.status == "checked"
    assert result.jobs[0].provider_id == "greenhouse:fictional:11"
    assert result.jobs[0].posted_at is None
    assert result.jobs[0].updated_at is not None
    assert result.jobs[0].description == "Maintain cloud infrastructure."
    assert result.jobs[1].posted_at is not None


def test_greenhouse_rate_limit_and_invalid_board_are_explicit():
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(429))) as client:
        provider = GreenhouseProvider(client)
        assert provider.search("fictional").status == "blocked"
        with pytest.raises(ValueError):
            provider.search("../internal")


def test_requirements_and_public_url_validation():
    job = JobPosting(url="https://example.org/jobs/1", title="Platform Engineer", company="Fictional",
                     description="Responsibilities:\n- Design and maintain infrastructure automation.\nRequired qualifications:\n- Experience with Python scripting and debugging.")
    assert any("infrastructure" in item["label"].lower() for item in requirements(job.description))
    for address in ("file:///tmp/file", "http://127.0.0.1:8765/", "https://name:pass@example.org/path"):
        with pytest.raises(ValueError):
            JobPosting(url=address, title="Role", company="Fictional")


def test_required_and_preferred_phrases_are_grounded_and_distinguished():
    description = (
        "Requirements:\n- Experience writing SQL queries and troubleshooting data quality.\n"
        "- Familiarity with Python.\nPreferred qualifications:\n- Data reporting and monitoring.\n"
        "- Perform other duties as assigned.\nBenefits:\n- Access to technical training."
    )
    items = requirements(description)
    assert items[0]["label"] == "writing SQL queries and troubleshooting data quality"
    assert items[1] == {"label": "Python", "source": "Familiarity with Python", "section": "required"}
    assert any(item["section"] == "preferred" and "data reporting" in item["label"].lower() for item in items)
    assert all(item["label"].lower() in item["source"].lower() for item in items)
    assert not any("other duties" in item["label"].lower() or "training" in item["label"].lower() for item in items)


def test_greenhouse_cannot_accept_a_different_provider_job_identity():
    def reply(_):
        return httpx.Response(200, json={"jobs": [
            {"id": 11, "title": "Role", "company_name": "Fictional",
             "absolute_url": "https://job-boards.greenhouse.io/different/jobs/19"},
        ]})
    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        result = GreenhouseProvider(client).search("fictional")
    assert result.status == "partial"
    assert not result.jobs and result.invalid == 1
