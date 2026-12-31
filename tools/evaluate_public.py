"""Synthetic cross-career fit evaluation; no applicant or live mailbox data."""
from datetime import datetime, timezone
import json

from career_core.fit import assess_fit
from career_core.postings import JobPosting
from career_core.profile import ApplicantProfile, EvidenceBullet, ExperienceRole, SearchPreferences


FAMILIES = [
    ("Security Analyst", ["SIEM", "incident response", "security monitoring"], "Investigated SIEM alerts and documented incident response."),
    ("Cloud Engineer", ["AWS", "Terraform", "Linux"], "Provisioned AWS infrastructure using Terraform and troubleshot Linux services."),
    ("DevOps Engineer", ["CI/CD", "Docker", "Git", "Kubernetes"], "Maintained CI/CD workflows and deployed Docker services with Kubernetes."),
    ("Identity Security Analyst", ["IAM", "SSO", "access reviews"], "Managed IAM permissions, SSO integrations and access reviews."),
    ("GRC Analyst", ["ISO 27001", "NIST", "risk assessments"], "Coordinated ISO 27001 control evidence and performed risk assessments."),
    ("Data Analyst", ["SQL", "Python", "data analysis"], "Built SQL reports and used Python for data analysis and reconciliation."),
    ("Office Administrator", ["scheduling", "documentation", "customer service"], "Coordinated scheduling, maintained records and responded to customer requests."),
    ("Retail Associate", ["customer service", "inventory", "point of sale"], "Assisted customers at the point of sale and reconciled inventory."),
    ("Warehouse Associate", ["inventory", "shipping", "equipment"], "Organized inventory, prepared shipments and performed equipment checks."),
    ("Service Assistant", ["customer service", "scheduling", "equipment"], "Helped visitors, prepared equipment and coordinated appointment schedules."),
]


def evaluate():
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    profiles = [ApplicantProfile(name=f"Fictional Applicant {i+1}", skills=skills, roles=[
        ExperienceRole(company="Example Employer", title=title, dates="January 2022 - December 2025",
                       bullets=[EvidenceBullet(text=evidence)])]) for i, (title, skills, evidence) in enumerate(FAMILIES)]
    rows = []
    for i, (title, skills, _) in enumerate(FAMILIES):
        for senior in (False, True):
            job = JobPosting(company="Example Company", title=("Senior " if senior else "")+title,
                url=f"https://example.invalid/jobs/{i}-{int(senior)}", location="Remote - United States",
                description="Required qualifications:\n"+("10+ years of related experience.\n" if senior else "2+ years of related experience.\n")+
                "\n".join(f"- Experience with {skill}." for skill in skills))
            for p, profile in enumerate(profiles):
                result = assess_fit(profile, job, SearchPreferences(), now=now)
                rows.append({"family": title, "profile": p, "senior": senior, "strong_label": p == i and not senior,
                             "score": result.score, "eligibility": result.eligibility})
    ordered = sorted((row for row in rows if row["score"] is not None), key=lambda row: -row["score"])
    top = ordered[:10]
    return {"comparisons": len(rows), "top_10_strong_matches": sum(row["strong_label"] for row in top),
            "hard_experience_blockers_at_80": sum(row["senior"] and (row["score"] or 0) >= 80 for row in rows),
            "same_family_scores": {title: next(row["score"] for row in rows if row["family"] == title and row["strong_label"])
                                   for title, _, _ in FAMILIES}}


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2))
