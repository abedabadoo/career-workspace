"""Verified source-only PDF creation with immutable local document versions."""
from __future__ import annotations

from pathlib import Path
from hashlib import sha256
import json
import tempfile
from uuid import uuid4

from career_core.workspace import RevisionConflict, Workspace
from resume_engine.layout import Selection, Typesetter
from resume_engine.models import Candidate
from resume_engine.profile_adapter import document_profile
from .selection import choose_source_content


class DocumentError(ValueError):
    pass


def build_verified_resume(workspace: Workspace, *, expected_revision: int, job_id: str | None) -> dict:
    profile, revision = workspace.profile()
    if revision != expected_revision:
        raise RevisionConflict("The profile changed. Review the saved profile before generating again.")
    posting = workspace.posting(job_id) if job_id is not None else None
    fit = workspace.assess_posting(posting, profile, workspace.preferences()) if posting else None
    try:
        source = document_profile(profile)
    except ValueError as exc:
        raise DocumentError(str(exc)) from exc
    selected = [Candidate(id=f"source-{bullet.id}", role_id=role.id, slot_id=bullet.id,
                          text=bullet.text, evidence_ids=[bullet.id])
                for role in source.roles for bullet in role.bullets]
    typesetter = Typesetter()
    try:
        if fit is not None:
            selection, included_skills = choose_source_content(source, selected, fit.matches, typesetter)
        else:
            blocks = typesetter.blocks(source, selected, source.skills)
            used = sum(block.height for block in blocks)
            selection = Selection(selected, blocks, used, typesetter.available - used, used <= typesetter.available, [])
            included_skills = source.skills
    except ValueError as exc:
        raise DocumentError("Some source text cannot fit the current verified template. Review long or unsupported text in the profile.") from exc
    if not selection.feasible:
        raise DocumentError("The confirmed source content exceeds the current one-page template. Select a smaller career track or review the source before exporting.")
    included = {candidate.slot_id for candidate in selection.selected}
    source_ids = [candidate.slot_id for candidate in selected]
    input_digest = sha256(json.dumps({"revision": revision, "job": job_id,
                                     "posting": posting.model_dump(mode="json", include={"title", "description"}) if posting else None,
                                     "evidence": [candidate.slot_id for candidate in selection.selected], "skills": included_skills},
                                    sort_keys=True).encode()).hexdigest()
    document_id = uuid4().hex
    documents = workspace.root / "documents"
    documents.mkdir(mode=0o700, exist_ok=True)
    if documents.is_symlink() or documents.is_junction() or not documents.resolve().is_relative_to(workspace.root):
        raise DocumentError("The document folder is not a safe local workspace folder.")
    final = documents / document_id
    with tempfile.TemporaryDirectory(prefix=".draft-", dir=documents) as staging:
        staged_pdf = Path(staging) / "Resume.pdf"
        details = typesetter.render(selection, staged_pdf)
        if not details["geometry_passed"]:
            raise DocumentError("The PDF did not pass its geometry or text checks. Review the included source and try again.")
        checks = {key: details[key] for key in (
            "pages", "geometry_passed", "bounds_passed", "full_page_passed", "fill_ratio",
            "bottom_gap_pt", "ink_bottom_gap_pt", "font_sizes", "template_fingerprint", "pdf_sha256", "issues"
        )}
        checks["selection"] = {"mode": "verified", "input_fingerprint": input_digest,
                               "selected_evidence_ids": [candidate.slot_id for candidate in selection.selected],
                               "omitted_evidence_ids": [identifier for identifier in source_ids if identifier not in included],
                               "selected_skills": included_skills,
                               "omitted_skills": [skill for skill in source.skills if skill not in included_skills]}
        if posting:
            checks["target"] = {"company": posting.company, "title": posting.title, "url": posting.url}
        final.mkdir(mode=0o700)
        destination = final / "Resume.pdf"
        try:
            staged_pdf.replace(destination)
            return workspace.add_document(document_id, job_id, revision, checks)
        except Exception:
            destination.unlink(missing_ok=True)
            final.rmdir()
            raise
