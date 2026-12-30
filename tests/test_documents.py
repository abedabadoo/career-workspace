from pathlib import Path

import pdfplumber
import pytest

from career_core.profile import ApplicantProfile, EvidenceBullet, ExperienceRole
from career_core.workspace import Workspace
from career_workspace.documents import DocumentError, build_verified_resume
from resume_engine.importing import inspect_document


def test_verified_pdf_uses_fixed_geometry_and_source_text(tmp_path):
    ws = Workspace(tmp_path / "public")
    profile = ApplicantProfile(name="Riley Morgan", email="riley@example.invalid",
        roles=[ExperienceRole(company="Fictional Studio", title="Technician", dates="2024 - 2025",
            bullets=[EvidenceBullet(text="Maintained a documented inventory of equipment."),
                     EvidenceBullet(text="Hypothetical result that must never be printed.", confirmed=False)])],
        interests=["Drawing"])
    ws.save_profile(profile, expected_revision=0)
    version = build_verified_resume(ws, expected_revision=1, job_id=None)
    path = ws.document_path(version["id"])
    assert path.name == "Resume.pdf"
    assert version["checks"]["geometry_passed"] is True
    with pdfplumber.open(path) as pdf:
        assert len(pdf.pages) == 1
        assert (pdf.pages[0].width, pdf.pages[0].height) == (612, 792)
        text = pdf.pages[0].extract_text()
    assert "Maintained a documented inventory of equipment." in text
    assert "Drawing" in text
    assert "Hypothetical result" not in text
    assert "Riley Morgan" in inspect_document("resume.pdf", path.read_bytes())["text"]
    path.write_bytes(b"corrupt")
    with pytest.raises(ValueError):
        ws.document_path(version["id"])


def test_sparse_source_is_exportable_and_overflow_is_explicit(tmp_path):
    ws = Workspace(tmp_path / "public")
    ws.save_profile(ApplicantProfile(name="Riley Morgan", skills=["Inventory"]), expected_revision=0)
    assert build_verified_resume(ws, expected_revision=1, job_id=None)["checks"]["geometry_passed"]
    ws.save_profile(ApplicantProfile(name="Riley Morgan", skills=["W" * 400]), expected_revision=1)
    with pytest.raises(DocumentError):
        build_verified_resume(ws, expected_revision=2, job_id=None)
    assert len(ws.documents()) == 1


def test_previous_verified_document_survives_profile_revision(tmp_path):
    ws = Workspace(tmp_path / "public")
    ws.save_profile(ApplicantProfile(name="Riley Morgan", skills=["Inventory"]), expected_revision=0)
    first = build_verified_resume(ws, expected_revision=1, job_id=None)
    original = ws.document_path(first["id"]).read_bytes()
    ws.save_profile(ApplicantProfile(name="Riley Morgan", skills=["Documentation"]), expected_revision=1)
    second = build_verified_resume(ws, expected_revision=2, job_id=None)
    assert second["id"] != first["id"]
    assert ws.document_path(first["id"]).read_bytes() == original
    assert len(ws.documents()) == 2


def test_docx_text_intake(tmp_path):
    from docx import Document

    target = tmp_path / "fictional.docx"
    document = Document()
    document.add_paragraph("Riley Morgan")
    document.add_paragraph("riley@example.invalid")
    document.add_paragraph("Reviewed inventory reports.")
    document.save(target)
    result = inspect_document(target.name, target.read_bytes())
    assert result["format"] == "docx"
    assert "Reviewed inventory reports." in result["text"]
    assert "Riley Morgan" in result["text"]
