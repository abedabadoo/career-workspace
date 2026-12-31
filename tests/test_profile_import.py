from career_core.profile import suggest_profile


def test_reviewable_resume_import_keeps_education_interests_and_separate_skill_categories():
    text = """Riley Morgan
riley@example.invalid | Chicago, IL, USA | linkedin.com/in/fictional-applicant
PROFESSIONAL EXPERIENCE
Example Organization    March 2022 – June 2025
Support Technician      Chicago, IL
• Maintained equipment inventories for the office team.
SKILLS, CERTIFICATIONS & INTERESTS
Skills: Inventory, Excel
Certifications: CompTIA Security+
Interests: Drawing, Cycling
EDUCATION
Example University    2018 – 2022
Bachelor of Science in Information Systems
"""
    profile, warnings = suggest_profile(text)
    assert profile.name == "Riley Morgan" and profile.location == "Chicago, IL, USA"
    assert profile.linkedin == "linkedin.com/in/fictional-applicant"
    assert profile.roles[0].title == "Support Technician" and profile.roles[0].location == "Chicago, IL"
    assert profile.education[0].degree == "Bachelor of Science in Information Systems"
    assert profile.skills == ["Inventory", "Excel"]
    assert profile.certifications == ["CompTIA Security+"] and profile.interests == ["Drawing", "Cycling"]
    assert warnings


def test_split_date_headers_and_duplicate_roles_are_present_for_review():
    text = """Riley Morgan
Experience
Example Organization
Support Technician
2023-01 – 2024-12
Maintained equipment inventories for the office team.
Example Organization
Support Technician
2023-01 – 2024-12
Documented recurring issues for the service team.
"""
    profile, warnings = suggest_profile(text)
    assert len(profile.roles) == 2
    assert len(profile.roles[0].bullets) == 1 and len(profile.roles[1].bullets) == 1
    assert profile.duplicate_roles()
    assert any("duplicate" in warning for warning in warnings)
