"""Exercise complete model-assisted drafts using fictional source profiles and PDF checks."""
import argparse
import json
from pathlib import Path
import tempfile
import time

import pdfplumber
from career_core.profile import ApplicantProfile, EvidenceBullet, ExperienceRole, SearchPreferences
from career_core.workspace import Workspace
from career_workspace.editor_engine import analyze_draft, build_content, review_items
from career_workspace.model_manager import ModelManager, ModelSelection
from resume_engine.editor_layout import plan_layout, render_layout
from resume_engine.editor_models import DraftRequest, ResumeTarget
from resume_engine.writing import acceptable_rewrite
from evaluate_documents import CASES


def evaluate(manager, selection):
    manager.select(selection)
    rows = []
    with tempfile.TemporaryDirectory(prefix="model-document-holdout-") as temporary:
        for index in (0, 1, 6, 8):
            title, target, terms, statements = CASES[index]
            profile = ApplicantProfile(name="Fictional Applicant", interests=["Ceramics", "Cycling"], skills=terms,
                availability="Weekends and evenings", roles=[ExperienceRole(company="Example Employer", title=title,
                    dates="2022 - 2025", bullets=[EvidenceBullet(text=statement) for statement in statements])])
            target_data = ResumeTarget(title=target, company="Example Company",
                description="Required qualifications:\n"+"\n".join(f"- Experience with {term}." for term in terms))
            modes = ("rewrite", "inspiration") if index == 0 else ("rewrite",)
            for mode in modes:
                workflow = "quick_part_time" if index >= 6 else "professional"
                request = DraftRequest(expected_revision=0, target=target_data, mode=mode, workflow=workflow)
                started = time.monotonic()
                draft = build_content(analyze_draft(profile, request, target_data, SearchPreferences()), writer=manager.writer_provider())
                destination = Path(temporary) / "resume.pdf"
                checks = render_layout(plan_layout(draft), destination)
                with pdfplumber.open(destination) as pdf:
                    text = " ".join(page.extract_text() or "" for page in pdf.pages).casefold()
                selected = [item for item in draft.bullets if item.included]
                source_by_id = {item.id: item.text for role in profile.roles for item in role.bullets}
                source_fidelity = all(
                    any(acceptable_rewrite(source_by_id[identifier], item.text) for identifier in item.evidence_ids if identifier in source_by_id)
                    for item in selected if item.origin != "example")
                reviews = {item["id"] for item in review_items(draft)}
                examples = [item for item in selected if item.origin == "example"]
                row = {"role": title, "mode": mode, "writer": draft.writer, "source_fidelity": source_fidelity,
                       "interests": "ceramics" in text and "cycling" in text, "geometry": checks["geometry_passed"],
                       "priority_count": len(terms), "priorities_in_pdf": sum(term.casefold() in text for term in terms),
                       "examples_require_review": all(item.id in reviews for item in examples), "examples": len(examples),
                       "actual_rewrites": sum(item.origin == "rewrite" for item in selected), "seconds": round(time.monotonic()-started,2)}
                rows.append(row)
                print(json.dumps(row), flush=True)
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--model", required=True)
    parser.add_argument("--backend", default="cpu")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    manager = ModelManager(Workspace(args.workspace))
    try:
        rows = evaluate(manager, ModelSelection(model_id=args.model, backend=args.backend))
        args.output.write_text(json.dumps(rows, indent=2)+"\n", encoding="utf-8")
    finally:
        manager.close()
