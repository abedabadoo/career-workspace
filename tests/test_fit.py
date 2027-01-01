from datetime import datetime, timedelta, timezone

from career_core.fit import assess_fit, priority_key
from career_core.postings import JobPosting
from career_core.profile import ApplicantProfile, EducationEntry, EvidenceBullet, ExperienceRole, SearchPreferences


NOW = datetime(2026, 1, 20, tzinfo=timezone.utc)


def test_general_cloud_infrastructure_title_with_concrete_cloud_evidence():
    person = ApplicantProfile(name="Fictional applicant", skills=["AWS", "Terraform", "Linux"], roles=[
        ExperienceRole(title="Cloud Engineer", company="Example Systems", dates="January 2022 - January 2026",
                       bullets=[EvidenceBullet(text="Provisioned AWS infrastructure with Terraform and troubleshot Linux services.")])])
    job = JobPosting(company="Example Employer", title="Cloud Infrastructure Engineer", url="https://example.invalid/jobs/infra",
                     location="Remote - United States", description="Required qualifications:\n- 3 years of relevant experience.\n- AWS\n- Terraform\n- Linux")
    fit = assess_fit(person, job, SearchPreferences(target_titles=["Cloud Engineer"]), now=NOW)
    assert fit.score >= 80
    assert any(match.requirement.label == "Cloud infrastructure" and match.status == "supported" for match in fit.matches)


def test_optional_preferences_exclude_only_explicit_conflicts():
    person = ApplicantProfile(name="Fictional applicant", skills=["SQL", "Python"],
        roles=[ExperienceRole(title="Data Analyst", company="Example Company", dates="2022 - 2026",
                              bullets=[EvidenceBullet(text="Built SQL reports using Python.")])])
    job = JobPosting(company="Example Employer", title="Data Analyst", url="https://example.invalid/jobs/data",
                     location="Remote - United States", workplace_type="remote",
                     description="Required qualifications:\n- SQL and Python.\n- 4 years of relevant experience.\nEmployment type: Full time\nAnnual salary: $60,000 - $80,000\nNo visa sponsorship.")
    prefs = SearchPreferences(workplace_preference="remote", employment_preference="part_time",
                              minimum_annual_usd=90000, maximum_required_years=3, requires_sponsorship=True)
    result = assess_fit(person, job, prefs, now=NOW)
    assert result.eligibility == "excluded" and result.score < 80
    assert all(any(word in reason for reason in result.reasons) for word in ("salary", "sponsorship", "employment type", "experience"))
    unclear = job.model_copy(update={"description": "Required qualifications:\n- SQL and Python."})
    assert assess_fit(person, unclear, prefs, now=NOW).eligibility == "review"


def applicant():
    return ApplicantProfile(
        name="Riley Morgan",
        roles=[
            ExperienceRole(title="Identity Security Analyst", company="Harbor Systems",
                           dates="January 2023 – December 2025", bullets=[
                               EvidenceBullet(id="identity", text="Managed IAM, SSO and access reviews for internal applications."),
                               EvidenceBullet(id="response", text="Investigated security incidents with Splunk and maintained response runbooks."),
                               EvidenceBullet(id="cloud", text="Provisioned AWS environments using Terraform and automated deployments."),
                               EvidenceBullet(id="docs", text="Maintained technical documentation and security compliance reports."),
                           ]),
            ExperienceRole(title="Security Operations Intern", dates="June 2023 – August 2023"),
        ],
        education=[EducationEntry(degree="Bachelor of Science")],
        skills=["AWS", "Azure", "Terraform", "Python", "Networking", "Documentation"],
        certifications=["CompTIA Security+"],
    )


def posting(title, description, *, days=1, location="Remote - United States"):
    return JobPosting(company="Example Employer", title=title, description=description,
                      url="https://example.org/careers/position", location=location,
                      posted_at=NOW - timedelta(days=days) if days is not None else None)


def evaluate(job, profile=None):
    return assess_fit(profile or applicant(), job, SearchPreferences(country="US"), now=NOW)


def test_identity_role_scores_high_and_names_actual_profile_evidence():
    job = posting("IAM Security Analyst", "Requirements:\n2+ years of security experience.\n"
                  "Experience with identity and access management (IAM), SSO, and access reviews.\n"
                  "Preferred qualifications:\nFamiliarity with SailPoint.")
    result = evaluate(job)
    assert result.score >= 80
    assert any(match.status == "supported" and any(item.id == "identity" for item in match.evidence)
               for match in result.matches)
    assert all(match.requirement.source for match in result.matches)
    assert result.eligibility != "excluded"


def test_degree_alternatives_do_not_grant_a_degree_the_applicant_lacks():
    job = posting("Databricks Platform Engineer", "Minimum qualifications:\n"
                  "Bachelor's degree and 12 or more years of related experience or a master's degree and 7 years of related experience.\n"
                  "Experience with Databricks and PySpark.\nPreferred qualifications:\nDatabricks certification.", days=0)
    result = evaluate(job)
    duration = next(match for match in result.matches if match.requirement.kind == "experience")
    assert [(path.degree_level, path.minimum_years) for path in duration.requirement.paths] == [("bachelor", 12), ("master", 7)]
    assert duration.status == "missing"
    assert result.score < 55


def test_occupation_and_unfamiliar_primary_specialty_have_separate_caps():
    civil = posting("Civil / Environmental Engineer", "Requirements:\n3+ years of experience.\n"
                    "Technical documentation and compliance reporting.")
    result = evaluate(civil)
    assert result.eligibility == "excluded" and result.score <= 30

    specialist = posting("Cloud Engineer (Nutanix NC2)", "Required qualifications:\n"
                         "2 years of hands-on experience with Nutanix Cloud Clusters (NC2).\n"
                         "Nutanix Prism, Nutanix AHV, AWS or Azure, and networking.")
    result = evaluate(specialist)
    assert result.score < 65
    assert any(match.requirement.kind == "experience" and match.status != "supported" for match in result.matches)
    # A self-reported tool name is evidence of familiarity, not an explicit two-year duration.
    profile = applicant()
    profile.skills.append("Nutanix NC2")
    assert evaluate(specialist, profile).score < 80


def test_recency_affects_priority_but_not_fit_and_unknown_dates_are_not_fresh():
    description = "Requirements:\n2 years of security experience.\nIAM, SSO and access reviews."
    recent = posting("Identity Analyst", description, days=2)
    older = posting("Identity Analyst", description, days=6)
    undated = posting("Identity Analyst", description, days=None)
    senior = posting("Senior Security Engineer", "Requirements:\n8+ years of security experience.\nIAM and SSO.", days=0)
    scores = [evaluate(job) for job in (recent, older, undated, senior)]
    assert scores[0].score == scores[1].score == scores[2].score
    ranked = sorted(zip((recent, older, undated, senior), scores), key=lambda pair: priority_key(*pair, now=NOW))
    assert ranked[0][0] == recent
    assert priority_key(older, scores[1], now=NOW) < priority_key(undated, scores[2], now=NOW)


def test_location_and_blank_profile_are_explicit():
    job = posting("IAM Analyst", "Requirements:\nIAM and SSO.", location="Remote - United Kingdom")
    result = evaluate(job)
    assert result.eligibility == "excluded"
    assert any("United Kingdom" in reason for reason in result.reasons)
    generic = posting("IAM Analyst", job.description, location="Remote")
    assert evaluate(generic).eligibility == "review"
    assert evaluate(generic, ApplicantProfile()).score is None
    europe = posting("IAM Analyst", job.description, location="Remote - Europe")
    assert evaluate(europe).eligibility == "excluded"
    canada = posting("IAM Analyst", job.description, location="Toronto, CA")
    canada.workplace_type = "remote"
    canada.location_countries = ["CA"]
    assert evaluate(canada).eligibility == "excluded"


def test_overlap_and_alternatives_are_not_double_counted():
    result = evaluate(posting("Security Analyst", "Requirements:\n4 years of security experience.\n"
                              "Certification: CompTIA Security+ or CCNA.\n"
                              "Experience with AWS or Azure."))
    duration = next(match for match in result.matches if match.requirement.kind == "experience")
    assert duration.status == "missing"
    assert result.relevant_months == 36
    cert = next(match for match in result.matches if match.requirement.kind == "certification")
    assert cert.status == "supported"
    assert set(cert.requirement.alternatives) == {"CompTIA Security+", "CCNA"}


def test_required_degree_subject_and_implicit_years_are_visible():
    job = posting("Security Analyst", "Requirements:\nBachelor's degree in Cybersecurity or a related technical field.\n"
                  "4+ years of security operations.\nIAM and SSO.")
    profile = applicant()
    profile.education = [EducationEntry(degree="Bachelor of Arts in History")]
    result = evaluate(job, profile)
    degree = next(match for match in result.matches if match.requirement.kind == "degree")
    assert degree.status == "related" and degree.requirement.degree_subjects == ["Cybersecurity"]
    tenure = next(match for match in result.matches if match.requirement.kind == "experience")
    assert tenure.requirement.paths[0].minimum_years == 4
    assert result.score < 80


def test_specific_tenure_requires_a_dated_role_or_explicit_duration():
    job = posting("Cloud Engineer (Nutanix NC2)", "Requirements:\n2 years of hands-on experience with Nutanix NC2.\nAWS and networking.")
    profile = applicant()
    profile.roles[0].bullets.append(EvidenceBullet(text="Operated Nutanix NC2 for 3 years across internal cloud environments."))
    result = evaluate(job, profile)
    tenure = next(match for match in result.matches if match.requirement.kind == "experience")
    assert tenure.status == "supported"
    assert any("3 years" in item.text for item in tenure.evidence)


def test_mandatory_conjunctions_survive_a_trailing_alternative():
    job = posting("Cloud Engineer", "Requirements:\nAWS, Terraform, Python and Docker or Kubernetes.\nCI/CD.")
    profile = ApplicantProfile(roles=[ExperienceRole(title="Cloud Engineer", dates="2022 – 2025", bullets=[EvidenceBullet(text="Managed AWS and CI/CD.")])], skills=["AWS", "CI/CD"])
    result = evaluate(job, profile)
    groups = [set(match.requirement.alternatives) for match in result.matches if match.requirement.kind == "skill"]
    assert {"Terraform"} in groups and {"Python"} in groups and {"Docker", "Kubernetes"} in groups
    assert result.score < 80


def test_unknown_specialty_and_mixed_requirement_are_retained():
    job = posting("Cloud Engineer", "Requirements:\n2 years of experience in Quantum Mesh.\n"
                  "AWS and specialized Flux Capacitor assurance.\nExperience working with a Scrum Master.")
    profile = ApplicantProfile(roles=[ExperienceRole(title="Cloud Engineer", dates="2020 – 2025", bullets=[EvidenceBullet(text="Managed AWS.")])], skills=["AWS"])
    result = evaluate(job, profile)
    tenure = next(match for match in result.matches if match.requirement.kind == "experience")
    assert tenure.requirement.paths[0].scope == ["Quantum Mesh"] and tenure.status != "supported"
    assert any("Flux Capacitor" in match.requirement.label for match in result.matches)
    assert not any(match.requirement.kind == "degree" for match in result.matches)
    assert result.score < 65


def test_alternative_degree_path_does_not_require_ten_years():
    job = posting("IAM Analyst", "Requirements:\nBachelor's degree or 10 years of relevant experience.\nIAM and SSO.")
    result = evaluate(job)
    duration = next(match for match in result.matches if match.requirement.kind == "experience")
    assert duration.status == "supported"
    assert duration.requirement.paths[0].degree_level == "bachelor"
    assert duration.requirement.paths[0].minimum_years == 0


def test_unknown_tool_can_be_an_accepted_alternative():
    job = posting("Cloud Engineer", "Requirements:\nExperience with AWS or ExampleCloud.")
    result = evaluate(job)
    requirement = next(match.requirement for match in result.matches if "ExampleCloud" in match.requirement.label)
    assert set(requirement.alternatives) == {"AWS", "ExampleCloud"}


def test_preferred_add_on_does_not_erase_a_required_minimum():
    job = posting("Cloud Engineer", "Requirements:\n2 years of cloud experience (5 years preferred).\nAWS (required), Azure (preferred).")
    result = evaluate(job)
    duration = next(match.requirement for match in result.matches if match.requirement.kind == "experience")
    assert duration.priority == "required" and duration.paths[0].minimum_years == 2
    azure = next(match.requirement for match in result.matches if match.requirement.label == "Microsoft Azure")
    assert azure.priority == "preferred"
