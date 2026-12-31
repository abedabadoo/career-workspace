from io import BytesIO
import time
from uuid import uuid4

from fastapi.testclient import TestClient
import pdfplumber

from career_core.workspace import Workspace
from career_workspace.draft_store import DraftStore
from career_workspace.editor_engine import build_content, review_items
from career_workspace.service import create_app
from resume_engine.editor_layout import plan_layout, render_layout
from resume_engine.editor_models import DraftBullet, DraftRequest, ResumeTarget
from resume_engine.models import Template


ORIGIN = "http://127.0.0.1:48124"
HEADERS = {"Origin": ORIGIN}
PROFILE = {
    "name": "Jordan Morgan", "email": "jordan@example.invalid", "location": "Columbus, OH",
    "availability": "Weekends and evenings", "skills": ["Python", "SQL", "Inventory control", "Customer service"],
    "certifications": ["First aid"], "interests": ["Ceramics", "Cycling"],
    "roles": [
        {"id": "role-1", "company": "Example Logistics", "title": "Operations Associate",
         "dates": "January 2022 - Present", "location": "Columbus, OH",
         "bullets": [
             {"id": "a", "text": "Resolved customer requests and explained order changes clearly during busy shifts."},
             {"id": "b", "text": "Maintained inventory records and reconciled 120 weekly shipment entries with warehouse colleagues."},
             {"id": "c", "text": "Documented daily equipment checks and escalated damaged inventory before processing."},
             {"id": "d", "text": "Built a Python report to compare SQL order records and identify incorrect delivery details."},
             {"id": "e", "text": "Coordinated shift handoffs, prioritized incoming work and maintained accurate service notes."},
             {"id": "f", "text": "Trained four new associates to follow documented procedures and communicate clearly with customers."},
             {"id": "unconfirmed", "text": "Invented experience should stay out.", "confirmed": False},
         ]},
        {"id": "role-2", "company": "Sample Cooperative", "title": "Service Desk Assistant",
         "dates": "August 2020 - December 2021", "location": "Dayton, OH",
         "bullets": [
             {"id": "g", "text": "Prepared workstations, organized supplies and maintained clean shared work areas."},
             {"id": "h", "text": "Monitored support requests, documented troubleshooting, and coordinated urgent handoffs."},
             {"id": "i", "text": "Assisted visitors with directions and resolved incoming scheduling questions."},
             {"id": "j", "text": "Tracked recurring inventory issues and provided accurate daily reports to supervisors."},
         ]},
    ],
    "education": [{"institution": "Example College", "degree": "Bachelor of Arts in Communication",
                   "dates": "2016 - 2020"}],
}


def authenticated(client):
    assert client.post("/api/session", headers=HEADERS, json={"launch_token": "editor-test-local"}).status_code == 200
    assert client.put("/api/profile", headers=HEADERS, json={"expected_revision": 0, "profile": PROFILE}).status_code == 200


def post(client, path, data):
    response = client.post(path, headers=HEADERS, json=data)
    assert response.status_code == 200, response.text
    return response.json()


def run_task(client, draft, operation="build"):
    base = f"/api/editor/drafts/{draft['id']}"
    work = post(client, f"{base}/{operation}", {"expected_revision": draft["revision"]})
    deadline = time.monotonic() + 12
    while work["status"] in {"queued", "running"} and time.monotonic() < deadline:
        time.sleep(.05)
        work = client.get(f"/api/editor/tasks/{work['id']}").json()
    assert work["status"] == "completed", work
    return client.get(base).json()


def test_editor_review_versioning_and_pdf_recovery(tmp_path):
    ws = Workspace(tmp_path / "workspace")
    with TestClient(create_app(ws, ORIGIN, launch_token="editor-test-local"), base_url=ORIGIN) as client:
        authenticated(client)
        posting = post(client, "/api/jobs", {"company": "Example Systems", "title": "Cloud Engineer",
            "url": "https://example.invalid/jobs/2", "description": "Requirements:\n- Python scripting\n- Infrastructure as code with Terraform\n- Kubernetes container management\n- Monitor service alerts"})
        draft = post(client, "/api/editor/drafts", {"expected_revision": 1, "target": {"job_id": posting["id"]}})
        assert draft["target"]["company"] == "Example Systems"
        assert not draft["built"] and draft["mode"] == "inspiration"
        assert draft["priorities"]
        base = f"/api/editor/drafts/{draft['id']}"
        priorities = [{"id": uuid4().hex, "label": "Terraform", "enabled": True}] + [
            {"id": item["match"]["requirement"]["id"], "label": item["match"]["requirement"]["label"], "enabled": item["enabled"]}
            for item in reversed(draft["priorities"])]
        updated = client.put(base, headers=HEADERS, json={"expected_revision": draft["revision"], "priorities": priorities})
        assert updated.status_code == 200, updated.text
        draft = run_task(client, updated.json())
        assert draft["preview"]["status"] == "ready", draft["preview"]
        assert draft["preview"]["checks"]["template"] == Template().model_dump()
        assert any(item["origin"] == "example" for item in draft["bullets"])
        assert draft["review_items"]
        assert ws.profile()[1] == 1
        assert len(ws.profile()[0].roles[0].bullets) == len(PROFILE["roles"][0]["bullets"])
        preview_path = DraftStore(ws).preview_path(DraftStore(ws).get(draft["id"]))
        exact = preview_path.read_bytes()
        preview_image = client.get(f"{base}/preview/1?revision={draft['revision']}")
        assert preview_image.status_code == 200 and preview_image.content.startswith(b"\x89PNG")
        refused = client.post(f"{base}/save", headers=HEADERS, json={"expected_revision": draft["revision"], "reviewed_ids": []})
        assert refused.status_code >= 400
        approved = {"expected_revision": draft["revision"], "reviewed_ids": [item["id"] for item in draft["review_items"]]}
        version = post(client, f"{base}/save", approved)
        assert post(client, f"{base}/save", approved)["id"] == version["id"]
        pdf_path = f"/api/documents/{version['id']}/pdf"
        assert client.get(pdf_path).content == exact
        with pdfplumber.open(BytesIO(exact)) as pdf:
            assert len(pdf.pages) == 1
            assert "Ceramics, Cycling" in pdf.pages[0].extract_text()
        exports = f"/api/documents/{version['id']}"
        destination = tmp_path / "my-pdfs" / "my-resume.pdf"
        destination.parent.mkdir()
        destination.write_bytes(b"existing")
        assert client.post(f"{exports}/export", headers=HEADERS, json={"path": str(destination)}).status_code == 409
        post(client, f"{exports}/export", {"path": str(destination), "overwrite": True})
        assert destination.read_bytes() == exact
        destination.unlink()
        assert not client.get(f"{exports}/exports").json()["exports"][0]["available"]
        post(client, f"{exports}/export", {"path": str(destination)})
        assert destination.read_bytes() == exact
        edited = client.put(base, headers=HEADERS, json={"expected_revision": draft["revision"], "summary": "Experienced operations professional."})
        assert edited.status_code == 200 and edited.json()["preview"] is None
        assert client.get(pdf_path).content == exact
    with TestClient(create_app(Workspace(ws.root), ORIGIN, launch_token="editor-test-local"), base_url=ORIGIN) as client:
        assert client.post("/api/session", headers=HEADERS, json={"launch_token": "editor-test-local"}).status_code == 200
        assert client.get(pdf_path).content == exact


def test_quick_part_time_verified_and_extended_layout(tmp_path):
    ws = Workspace(tmp_path / "workspace")
    from career_core.profile import ApplicantProfile
    ws.save_profile(ApplicantProfile.model_validate(PROFILE), expected_revision=0)
    store = DraftStore(ws)
    target = ResumeTarget(description="Studio Assistant at Example Cafe\nGreet visitors, organize supplies, clean work areas, and communicate with guests. Weekend availability.")
    draft = store.create(DraftRequest(expected_revision=1, target=target, workflow="quick_part_time", mode="verified"))
    assert draft.target.title == "Studio Assistant" and draft.target.company == "Example Cafe"
    built = build_content(draft)
    assert len([bullet for bullet in built.bullets if bullet.included]) >= 5
    assert "Weekends and evenings" in built.summary
    assert not review_items(built)
    assert all(item.origin == "source" and "Invented" not in item.text for item in built.bullets)
    checks = render_layout(plan_layout(built), tmp_path / "quick.pdf")
    assert checks["geometry_passed"], checks["issues"]
    additional = [DraftBullet(role_id="role-1", included=True, text=f"Prepared documentation for project {i} and coordinated its service requests with colleagues, recording the results and verifying details before closing each request.") for i in range(10)]
    extended = built.model_copy(update={"page_size": "a4", "page_limit": 2,
        "bullets": [item.model_copy(update={"included": True}) for item in built.bullets] + additional})
    checks = render_layout(plan_layout(extended), tmp_path / "extended.pdf")
    assert checks["geometry_passed"], checks["issues"]
    assert checks["pages"] == 2
    assert checks["template"]["body_size"] == Template().body_size
    assert checks["template"]["margin_left"] == Template().margin_left


def test_opt_in_automatic_preparation_creates_a_draft_only(tmp_path, monkeypatch):
    from career_workspace.editor_tasks import ResumeWorker
    monkeypatch.setattr(ResumeWorker, "_can_auto", lambda self, settings: settings.auto_enabled)
    workspace = Workspace(tmp_path / "workspace")
    with TestClient(create_app(workspace, ORIGIN, launch_token="editor-test-local"), base_url=ORIGIN) as client:
        authenticated(client)
        job = post(client, "/api/jobs", {"company": "Example Warehouse", "title": "Cloud Engineer",
                   "url": "https://example.invalid/jobs/3", "description": "Requirements:\n- Python scripting\n- Terraform deployments\n- Monitor service alerts."})
        assert not client.get("/api/editor/settings").json()["auto_enabled"]
        defaults = client.get("/api/editor/settings").json()
        assert client.put("/api/editor/settings", headers=HEADERS, json=defaults | {"auto_enabled": True, "auto_threshold": 0}).is_success
        deadline = time.monotonic() + 8
        drafts = []
        while time.monotonic() < deadline:
            drafts = client.get(f"/api/editor/drafts?job_id={job['id']}").json()["drafts"]
            if drafts and drafts[0]["built"] and drafts[0]["preview_status"] == "ready":
                break
            time.sleep(.05)
        assert len(drafts) == 1 and drafts[0]["automatic"] and drafts[0]["preview_status"] == "ready"
        assert not client.get("/api/state").json()["documents"]
