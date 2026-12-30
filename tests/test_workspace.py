import json

import pytest

from career_core.profile import ApplicantProfile, ExperienceRole, EvidenceBullet, SearchPreferences
from career_core.postings import JobPosting
from career_core.workspace import RevisionConflict, Workspace, WorkspaceError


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
