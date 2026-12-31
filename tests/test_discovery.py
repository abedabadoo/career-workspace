import httpx
import pytest

from career_core.discovery import AshbyProvider, GreenhouseProvider, LeverProvider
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


def test_lever_preserves_full_requirements_and_does_not_invent_a_posted_date():
    identifier = "887cade4-e871-404b-a34a-4aaca12dd178"

    def reply(request):
        assert request.url.host == "api.lever.co"
        assert request.url.params["mode"] == "json"
        return httpx.Response(200, json=[{
            "id": identifier, "text": "Cloud Support Engineer", "country": "US",
            "categories": {"location": "Remote", "allLocations": ["Remote", "Seattle"]},
            "descriptionPlain": "Support cloud customers.", "workplaceType": "remote",
            "lists": [{"text": "Requirements", "content": "<li>SQL and Python</li>"}],
            "additionalPlain": "Closing information.", "createdAt": 1234567890,
            "hostedUrl": f"https://jobs.lever.co/example-board/{identifier}",
            "applyUrl": f"https://jobs.lever.co/example-board/{identifier}/apply",
        }])
    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        result = LeverProvider(client).search("example-board")
    assert result.status == "checked" and result.provider == "lever"
    job = result.jobs[0]
    assert job.posted_at is None and job.date_source == "unknown"
    assert job.workplace_type == "remote" and job.location_countries == ["US"]
    assert "Requirements:\nSQL and Python" in job.description
    assert len(job.source_urls) == 2 and job.provider_id == f"lever:example-board:{identifier}"


def test_ashby_keeps_public_listed_jobs_and_distinguishes_republication():
    identifier = "887cade4-e871-404b-a34a-4aaca12dd178"
    job_url = f"https://jobs.ashbyhq.com/ExampleBoard/{identifier}"
    row = {"title": "Support Engineer", "location": "Remote", "isListed": True,
           "isRemote": True, "workplaceType": "Hybrid", "descriptionPlain": "Requirements:\nSQL.",
           "publishedAt": "2025-12-01T12:00:00+00:00", "jobUrl": job_url, "applyUrl": job_url + "/apply",
           "address": {"postalAddress": {"addressCountry": "Canada"}},
           "secondaryLocations": [{"location": "New York", "address": {"addressCountry": "USA"}}]}

    def reply(request):
        assert request.url == "https://api.ashbyhq.com/posting-api/job-board/ExampleBoard?includeCompensation=false"
        return httpx.Response(200, json={"jobs": [row, dict(row, isListed=False)]})
    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        result = AshbyProvider(client).search("ExampleBoard")
    assert result.status == "checked" and len(result.jobs) == 1 and result.filtered == 1
    job = result.jobs[0]
    assert job.date_source == "last_published" and job.posted_at.year == 2025
    assert job.workplace_type == "hybrid" and job.location_countries == ["Canada", "USA"]
    assert job.provider_id == f"ashby:exampleboard:{identifier}"


def test_provider_reports_backoff_and_rejects_a_mismatched_lever_id():
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(429, headers={"Retry-After": "90"}))) as client:
        result = AshbyProvider(client).search("example")
    assert result.status == "blocked" and result.retry_after_seconds == 90
    assert result.provider_throttled
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(403))) as client:
        denied = AshbyProvider(client).search("example")
    assert denied.status == "blocked" and not denied.provider_throttled
    row = {"id": "887cade4-e871-404b-a34a-4aaca12dd178", "text": "Role",
           "hostedUrl": "https://jobs.lever.co/wrong/8fc2d98f-4297-4dad-a0ce-078156ef4e77"}
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=[row]))) as client:
        result = LeverProvider(client).search("example")
    assert result.status == "partial" and result.invalid == 1 and not result.jobs


def test_greenhouse_detail_checks_the_true_publication_date():
    job = JobPosting(url="https://boards.greenhouse.io/example/jobs/11", company="example", title="Cloud Engineer",
                     source="greenhouse", ats_board="example", public_job_id="11", company_name_verified=False)

    def reply(request):
        assert request.url.path == "/v1/boards/example/jobs/11"
        return httpx.Response(200, json={"id": 11, "company_name": "Example Employer", "first_published": "2025-11-02T00:00:00Z",
                                         "updated_at": "2025-12-31T00:00:00Z"})
    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        checked = GreenhouseProvider(client).verify_date(job)
    assert checked.date_source == "first_published" and checked.posted_at.month == 11
    assert checked.company == "Example Employer" and checked.company_name_verified and checked.date_checked_at


def test_lever_page_budget_continues_at_the_next_offset():
    offsets = []

    def reply(request):
        offset = int(request.url.params["skip"])
        offsets.append(offset)
        if offset >= 500:
            return httpx.Response(200, json=[])
        identifier = "887cade4-e871-404b-a34a-4aaca12dd178"
        return httpx.Response(200, json=[{"id": identifier, "text": "Role", "hostedUrl": f"https://jobs.lever.co/example/{identifier}"}] * 100)
    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        provider = LeverProvider(client)
        first = provider.search("example")
        second = provider.search("example", cursor=first.next_cursor)
    assert first.status == "partial" and first.next_cursor == 500
    assert offsets == [0, 100, 200, 300, 400, 500]
    assert second.status == "checked" and second.next_cursor == 0
