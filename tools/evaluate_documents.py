"""Render fictional source-based resume holdouts and measure coverage and PDF checks."""
import argparse
import json
from pathlib import Path
import tempfile
import time

import pdfplumber
from career_core.profile import ApplicantProfile, EducationEntry, EvidenceBullet, ExperienceRole, SearchPreferences
from career_workspace.editor_engine import analyze_draft, build_content
from resume_engine.editor_layout import plan_layout, render_layout
from resume_engine.editor_models import DraftRequest, ResumeTarget
from resume_engine.writing import acceptable_rewrite

CASES = [
    ("SOC Analyst", "Security Analyst", ["SIEM", "EDR", "incident response"], ["Investigated SIEM alerts and recorded escalation decisions.", "Reviewed EDR telemetry for suspicious endpoint activity.", "Supported incident response handoffs with concise investigation notes."]),
    ("Cloud Engineer", "Cloud Infrastructure Engineer", ["AWS", "Terraform", "Linux"], ["Provisioned AWS test resources with Terraform and validated access permissions.", "Troubleshot Linux service failures and documented recovery procedures.", "Reviewed infrastructure changes before production deployment."]),
    ("DevOps Engineer", "Site Reliability Engineer", ["CI/CD", "Docker", "Kubernetes"], ["Maintained CI/CD workflows and validated deployments before release.", "Built Docker images and reviewed their configuration.", "Monitored Kubernetes service health and recorded remediation steps."]),
    ("IAM Analyst", "Identity Security Analyst", ["IAM", "SSO", "access reviews"], ["Reviewed IAM permissions and coordinated removal of unused access.", "Investigated SSO issues and documented workarounds.", "Conducted recurring access reviews with application owners."]),
    ("GRC Analyst", "Security Compliance Analyst", ["ISO 27001", "NIST", "risk assessments"], ["Collected ISO 27001 control evidence and documented exceptions.", "Mapped procedures to NIST control requirements.", "Performed risk assessments and tracked remediation owners."]),
    ("Data Analyst", "Reporting Analyst", ["SQL", "Python", "data analysis"], ["Built SQL queries to reconcile reporting records.", "Used Python to flag repeat data errors and document their causes.", "Conducted data analysis and explained discrepancies to stakeholders."]),
    ("Office Assistant", "Office Administrator", ["scheduling", "documentation", "customer service"], ["Coordinated appointment scheduling and managed calendar changes.", "Updated documentation and maintained accurate records.", "Provided customer service across telephone and in-person requests."]),
    ("Retail Associate", "Store Associate", ["inventory", "customer service", "point of sale"], ["Reconciled weekly inventory records and documented damaged products.", "Provided customer service during busy shifts and resolved order questions.", "Processed point of sale transactions and followed cash handling procedures."]),
    ("Service Desk Assistant", "Studio Assistant", ["supplies", "scheduling", "customer service"], ["Organized supplies and prepared shared spaces for visitors.", "Coordinated scheduling changes and communicated them to colleagues.", "Provided customer service and welcomed visitors during weekend shifts."]),
]


def evaluate():
    rows = []
    with tempfile.TemporaryDirectory(prefix="fictional-resume-holdout-") as temporary:
        for index, (title, target, terms, statements) in enumerate(CASES):
            for long in (False, True):
                source = [EvidenceBullet(text=text) for text in statements]
                extra = [EvidenceBullet(text=f"Recorded routine handoff information for work group {n} and checked that forms were complete before filing them.") for n in range(15)]
                roles = [ExperienceRole(company="Example Employer", title=title, dates="2022 - 2025", bullets=source + (extra if long else []))]
                if long:
                    roles.append(ExperienceRole(company="Sample Cooperative", title="Administrative Assistant", dates="2020 - 2022",
                                                bullets=[EvidenceBullet(text="Organized shared records and helped colleagues prepare monthly reports.")]))
                profile = ApplicantProfile(name="Fictional applicant", skills=terms, roles=roles, interests=["Ceramics", "Cycling"],
                    availability="Weekends and evenings", education=[EducationEntry(institution="Example College", degree="Bachelor of Arts")])
                target_data = ResumeTarget(title=target, company="Example Company", description="Required qualifications:\n"+"\n".join(f"- Experience with {term}." for term in terms))
                for mode in ("verified", "rewrite"):
                    for workflow in ("professional", "quick_part_time") if index >= 6 else ("professional",):
                        request = DraftRequest(expected_revision=0, target=target_data, mode=mode, workflow=workflow)
                        started = time.monotonic()
                        draft = build_content(analyze_draft(profile, request, target_data, SearchPreferences()))
                        destination = Path(temporary) / "resume.pdf"
                        checks = render_layout(plan_layout(draft), destination)
                        with pdfplumber.open(destination) as pdf:
                            text = " ".join(page.extract_text() or "" for page in pdf.pages).casefold()
                        selected = [bullet for bullet in draft.bullets if bullet.included]
                        source_by_id = {bullet.id: bullet.text for role in roles for bullet in role.bullets}
                        fidelity = all(any(acceptable_rewrite(source_by_id[id], bullet.text) for id in bullet.evidence_ids if id in source_by_id) for bullet in selected)
                        bullet_coverage = sum(any(term.casefold() in bullet.text.casefold() for bullet in selected) for term in terms)
                        rows.append({"role": title, "long": long, "mode": mode, "workflow": workflow, "priority_count": len(terms),
                                     "priorities_in_bullets": bullet_coverage, "priorities_in_pdf": sum(term.casefold() in text for term in terms),
                                     "interests": "ceramics" in text and "cycling" in text, "source_fidelity": fidelity,
                                     "geometry": checks["geometry_passed"], "bullets": len(selected), "seconds": round(time.monotonic()-started, 3)})
    priority_count = sum(row["priority_count"] for row in rows)
    return {"documents": len(rows), "bullet_priority_coverage": sum(row["priorities_in_bullets"] for row in rows)/priority_count,
            "pdf_priority_coverage": sum(row["priorities_in_pdf"] for row in rows)/priority_count,
            "interests_preserved": sum(row["interests"] for row in rows), "source_fidelity": sum(row["source_fidelity"] for row in rows),
            "geometry_passed": sum(row["geometry"] for row in rows), "maximum_duration_seconds": max(row["seconds"] for row in rows), "rows": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = evaluate()
    if args.output:
        args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({key: value for key, value in result.items() if key != "rows"}, indent=2))
