"""Adapt the canonical applicant profile to the fixed renderer."""
from career_core.profile import ApplicantProfile
from .models import Bullet, Education, Profile, Role


def document_profile(profile: ApplicantProfile) -> Profile:
    if not profile.name:
        raise ValueError("Add your name to the profile before creating a resume.")
    allowed = profile.active_evidence()
    roles = []
    for role in profile.roles:
        if not (role.company or role.title or role.bullets):
            continue
        if not role.company or not role.title:
            raise ValueError("Complete the company and position for each included role.")
        bullets = [Bullet(id=bullet.id, text=bullet.text) for bullet in role.bullets
                   if bullet.confirmed and (allowed is None or bullet.id in allowed)]
        roles.append(Role(id=role.id, company=role.company, title=role.title,
                          dates=role.dates, location=role.location, bullets=bullets))
    education = [Education(institution=item.institution, degree=item.degree,
                           dates=item.dates, detail=item.detail)
                 for item in profile.education if item.institution or item.degree]
    if not (roles or education or profile.skills or profile.certifications or profile.interests or profile.availability):
        raise ValueError("Add some experience, education, skills or other useful source details first.")
    return Profile(name=profile.name,
                   contact=" | ".join(item for item in (profile.email, profile.phone, profile.location, profile.linkedin) if item),
                   roles=roles, education=education, skills=profile.skills,
                   certifications="; ".join(profile.certifications), interests=", ".join(profile.interests))
