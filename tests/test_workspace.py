import json
from datetime import timedelta

import pytest

from career_core.profile import ApplicantProfile, ExperienceRole, EvidenceBullet, SearchPreferences
from career_core.postings import JobPosting, utc_now
from career_core.workspace import SCHEMA, RevisionConflict, Workspace, WorkspaceError


def fictional_profile():
    return ApplicantProfile(
        name="Jordan Morgan",
        email="jordan@example.invalid",
        availability="Weekdays after 10",
        roles=[
            ExperienceRole(
                company="Northwind Fictional",
                title="Support Specialist",
                dates="2023 - 2025",
                bullets=[EvidenceBullet(text="Documented recurring support requests and reduced response delays.")],
            )
        ],
        interests=["Cycling"],
    )


def posting(**changes):
    return JobPosting(
        url="https://job-boards.greenhouse.io/fictional/jobs/123",
        company="Fictional employer",
        title="Support Engineer",
        **changes,
    )


def test_empty_workspace_and_explicit_ownership(tmp_path):
    unrelated = tmp_path / "other"
    unrelated.mkdir()
    (unrelated / "sentinel.txt").write_text("leave this alone")
    with pytest.raises(WorkspaceError):
        Workspace(unrelated)
    assert list(unrelated.iterdir()) == [unrelated / "sentinel.txt"]

    workspace = Workspace(tmp_path / "public")
    assert workspace.profile()[0].name == ""
    assert workspace.profile()[1] == 0
    assert workspace.jobs() == []
    assert workspace.onboarding_step() == 0


def test_profile_revision_and_resume_onboarding(tmp_path):
    root = tmp_path / "public"
    first = Workspace(root)
    assert first.save_profile(fictional_profile(), expected_revision=0) == 1
    first.set_onboarding_step(2)
    with pytest.raises(RevisionConflict):
        first.save_profile(ApplicantProfile(name="Another applicant"), expected_revision=0)
    reopened = Workspace(root)
    saved, revision = reopened.profile()
    assert revision == 1
    assert saved.name == "Jordan Morgan"
    assert saved.availability == "Weekdays after 10"
    assert reopened.onboarding_step() == 2


def test_provider_duplicate_does_not_restore_applied_or_removed(tmp_path):
    ws = Workspace(tmp_path / "public")
    first, created = ws.put_job(posting())
    assert created
    ws.set_job_state(first, "applied")
    same, created = ws.put_job(JobPosting(
        url="https://boards.greenhouse.io/fictional/jobs/123?utm_source=alert",
        company="Fictional employer", title="Support Engineer",
    ))
    assert same == first and not created
    assert ws.jobs()[0]["state"] == "applied"
    ws.set_job_state(first, "removed")
    same, created = ws.put_job(posting())
    assert same == first and not created
    assert ws.jobs() == []


def test_backup_round_trip_and_tampering(tmp_path):
    ws = Workspace(tmp_path / "public")
    ws.save_profile(fictional_profile(), expected_revision=0)
    ws.save_preferences(SearchPreferences(target_titles=["Support Engineer"], greenhouse_boards=["fictional"]))
    job_id, _ = ws.put_job(posting())
    ws.set_job_state(job_id, "applied")
    backup = ws.backup()
    restored = Workspace(tmp_path / "restored")
    assert restored.preview_backup(backup)["jobs"] == 1
    restored.restore_backup(backup, expected_revision=0)
    assert restored.profile()[0].name == fictional_profile().name
    assert restored.jobs()[0]["state"] == "applied"
    assert restored.preferences().greenhouse_boards == ["fictional"]
    tampered = json.loads(backup)
    tampered["payload"]["profile"]["name"] = "Unexpected replacement"
    with pytest.raises(WorkspaceError):
        restored.restore_backup(json.dumps(tampered), expected_revision=1)
    assert restored.profile()[0].name == fictional_profile().name


def test_aliases_tombstones_and_different_requisitions(tmp_path):
    ws = Workspace(tmp_path / "public")
    original = "https://example.org/careers/support/98"
    provider_url = "https://boards.greenhouse.io/fictional/jobs/98"
    job = JobPosting(url=original, company="Example Employer", title="Support Specialist",
                     source="greenhouse", ats_board="fictional", public_job_id="98", source_urls=[provider_url])
    job_id, _ = ws.put_job(job)
    ws.set_job_state(job_id, "applied")
    ws.set_job_state(job_id, "applied")
    duplicate, created = ws.put_job(JobPosting(url=provider_url + "?utm_source=alert", company="Example Employer", title="Support Specialist"))
    assert not created and duplicate == job_id
    assert ws.job(job_id)["state"] == "applied"
    distinct, created = ws.put_job(JobPosting(url="https://boards.greenhouse.io/fictional/jobs/99", company="Example Employer", title="Support Specialist"))
    assert created and distinct != job_id
    with ws.connection() as db:
        assert db.execute("SELECT COUNT(*) FROM application_events WHERE job_id=?", (job_id,)).fetchone()[0] == 1


def test_age_cleanup_only_removes_known_old_opportunities_and_legacy_backup(tmp_path):
    ws = Workspace(tmp_path / "public")
    now = utc_now()
    for index, posted_at in enumerate((now - timedelta(days=8), None, now - timedelta(days=2), now - timedelta(days=10))):
        job_id, _ = ws.put_job(JobPosting(url=f"https://example.org/jobs/{index}", company="Fictional", title="Support Specialist",
                                          posted_at=posted_at, first_seen_at=now - timedelta(days=20)))
        if index == 3:
            ws.set_job_state(job_id, "applied")
    assert ws.remove_old_jobs() == 1
    assert len(ws.jobs()) == 3
    tombstone = next(job for job in ws.jobs(include_removed=True) if job["state"] == "removed")
    known_old = JobPosting(url=tombstone["url"], company="Fictional", title="Support Specialist")
    assert ws.put_job(known_old)[1] is False
    assert ws.job(tombstone["id"])["state"] == "removed"
    # Version-one record backups remain importable after upgrading the schema.
    legacy = json.loads(ws.backup())
    legacy["schema"] = 1
    restored = Workspace(tmp_path / "restore")
    restored.restore_backup(json.dumps(legacy), expected_revision=0)
    assert sorted(job["state"] for job in restored.jobs(include_removed=True)) == ["applied", "opportunity", "opportunity", "removed"]


def test_existing_schema_one_workspace_upgrades_in_place(tmp_path):
    ws = Workspace(tmp_path / "public")
    job_id, _ = ws.put_job(posting())
    ws.set_job_state(job_id, "applied")
    with ws.connection() as db, db:
        db.execute("DROP TABLE application_events")
        db.execute("DROP TABLE job_links")
        db.execute("DROP TABLE source_status")
        db.execute("PRAGMA user_version=1")
    upgraded = Workspace(ws.root)
    assert upgraded.job(job_id)["state"] == "applied"
    with upgraded.connection() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA
        assert db.execute("SELECT COUNT(*) FROM job_links").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM application_events").fetchone()[0] == 1
