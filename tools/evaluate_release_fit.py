"""Frozen, fictional fit holdout across six technical career families and experience levels."""
from datetime import datetime, timezone
import json
from pathlib import Path
import argparse

from career_core.fit import assess_fit
from career_core.postings import JobPosting
from career_core.profile import ApplicantProfile, EducationEntry, EvidenceBullet, ExperienceRole, SearchPreferences

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
# Each family includes two genuinely relevant alternatives and a specific specialization gap.
FAMILIES = [
    ("SOC Analyst", "Security Analyst", ["SIEM", "EDR", "incident response"], "Investigated SIEM alerts, reviewed EDR telemetry and documented incident response handoffs.", "malware reverse engineering", "Managed investigations and coordinated triage for security incidents."),
    ("Cloud Engineer", "Cloud Infrastructure Engineer", ["AWS", "Terraform", "Linux"], "Provisioned AWS infrastructure using Terraform and resolved Linux service failures.", "Nutanix NC2", "Maintained infrastructure changes, access controls and service health."),
    ("DevOps Engineer", "Site Reliability Engineer", ["CI/CD", "Docker", "Kubernetes", "monitoring"], "Maintained CI/CD workflows, deployed Docker containers to Kubernetes and monitored services.", "Databricks", "Troubleshot production deployments and documented incident handoffs."),
    ("IAM Analyst", "Identity Security Analyst", ["IAM", "SSO", "access reviews"], "Managed IAM access reviews and investigated SSO authentication issues.", "SailPoint IdentityIQ", "Coordinated access remediation with system owners."),
    ("GRC Analyst", "Security Compliance Analyst", ["ISO 27001", "NIST", "risk assessments"], "Collected ISO 27001 evidence, mapped NIST controls and performed risk assessments.", "FedRAMP", "Reviewed audit findings and documented control remediation."),
    ("Data Analyst", "Business Intelligence Analyst", ["SQL", "Python", "data analysis", "reporting"], "Built SQL reports, used Python for data analysis and reconciled reporting records.", "Microsoft Fabric", "Validated reports and explained data discrepancies to stakeholders."),
]


def evaluate():
    profiles = []
    jobs = []
    for index, (title, alternate, skills, evidence, specialty, secondary) in enumerate(FAMILIES):
        for years in (1, 3, 7):
            profile = ApplicantProfile(name=f"Fictional applicant {index}-{years}", location="Ohio, USA", skills=skills,
                education=[EducationEntry(institution="Example College", degree="Bachelor of Science in Information Technology")],
                roles=[ExperienceRole(company="Example Employer", title=title, dates=f"January {2026-years} - December 2025",
                    bullets=[EvidenceBullet(text=evidence), EvidenceBullet(text=secondary)])])
            profiles.append((index, years, profile, SearchPreferences(target_titles=[title, alternate], location="Ohio, USA")))
        requirements = "\n".join(f"- Experience with {skill}." for skill in skills)
        variants = [
            (title, "Required qualifications:\n- 2 years of related experience.\n"+requirements, "Remote - United States", 2, "regular"),
            (alternate, "Responsibilities:\n"+secondary+"\nRequired qualifications:\n"+requirements+"\n- 3 years of relevant experience.\nPreferred qualifications:\n- Python.", "Remote - United States", 3, "regular"),
            ("Senior " + title, "Required qualifications:\n- 10 years of related experience.\n"+requirements, "Remote - United States", 10, "experience"),
            (title + " ("+specialty+")", "Required qualifications:\n- Experience with "+specialty+".\n"+requirements, "Remote - United States", 0, "specialty"),
            (title, "Required qualifications:\n"+requirements, "Remote - United Kingdom", 0, "location"),
            ("Junior " + title, "Required qualifications:\n- 1 year of related experience.\n"+requirements+"\nPreferred qualifications:\n- Relevant certification.", "Remote - United States", 1, "regular"),
        ]
        for variant, (job_title, description, location, minimum, kind) in enumerate(variants):
            job = JobPosting(company="Example Company", title=job_title, url=f"https://example.invalid/jobs/{index}-{variant}",
                             description=description, location=location)
            jobs.append((index, minimum, kind, job))
    rows = []
    for family, years, profile, preferences in profiles:
        for target, minimum, kind, job in jobs:
            # Labels use only authored qualifications and explicit disqualifiers, independently of engine scores.
            strong = family == target and kind == "regular" and years >= minimum
            hard = kind == "location" or (family == target and (kind == "experience" or kind == "specialty" or years < minimum))
            result = assess_fit(profile, job, preferences, now=NOW)
            rows.append({"profile": f"{family}-{years}", "job": job.url.rsplit("/",1)[-1], "kind": kind,
                         "score": result.score, "eligibility": result.eligibility, "strong": strong, "hard": hard})
    top = sorted(rows, key=lambda row: -(row["score"] or 0))[:10]
    escaped = [row for row in rows if row["hard"] and (row["score"] or 0) >= 80]
    return {"comparisons": len(rows), "strong_labels": sum(row["strong"] for row in rows),
            "top_10_precision": sum(row["strong"] for row in top) / len(top), "hard_blocker_escapes": escaped,
            "strong_at_80": sum(row["strong"] and (row["score"] or 0) >= 80 for row in rows), "rows": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = evaluate()
    if args.output:
        args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({key: value for key, value in result.items() if key != "rows"}, indent=2))
