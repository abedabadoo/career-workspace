"""Neutral evidence, applicant profile and search preferences."""
from __future__ import annotations

import re
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def new_id() -> str:
    return uuid4().hex


class LocalModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class EvidenceBullet(LocalModel):
    id: str = Field(default_factory=new_id, min_length=1, max_length=80)
    text: str = Field(min_length=1, max_length=2000)
    confirmed: bool = True


class ExperienceRole(LocalModel):
    id: str = Field(default_factory=new_id, min_length=1, max_length=80)
    company: str = Field(default="", max_length=200)
    title: str = Field(default="", max_length=200)
    dates: str = Field(default="", max_length=100)
    location: str = Field(default="", max_length=150)
    bullets: list[EvidenceBullet] = Field(default_factory=list, max_length=30)


class EducationEntry(LocalModel):
    institution: str = Field(default="", max_length=200)
    degree: str = Field(default="", max_length=200)
    dates: str = Field(default="", max_length=100)
    detail: str = Field(default="", max_length=200)


class CareerTrack(LocalModel):
    id: str = Field(default_factory=new_id, min_length=1, max_length=80)
    label: str = Field(min_length=1, max_length=100)
    target_titles: list[str] = Field(default_factory=list, max_length=40)
    evidence_ids: list[str] = Field(default_factory=list, max_length=360)


class ApplicantProfile(LocalModel):
    name: str = Field(default="", max_length=150)
    email: str = Field(default="", max_length=250)
    phone: str = Field(default="", max_length=70)
    location: str = Field(default="", max_length=150)
    linkedin: str = Field(default="", max_length=300)
    availability: str = Field(default="", max_length=300)
    roles: list[ExperienceRole] = Field(default_factory=list, max_length=12)
    education: list[EducationEntry] = Field(default_factory=list, max_length=10)
    skills: list[str] = Field(default_factory=list, max_length=120)
    certifications: list[str] = Field(default_factory=list, max_length=40)
    interests: list[str] = Field(default_factory=list, max_length=30)
    tracks: list[CareerTrack] = Field(default_factory=list, max_length=12)
    active_track_id: str | None = Field(default=None, max_length=80)

    @field_validator("skills", "certifications", "interests")
    @classmethod
    def visible_terms(cls, terms: list[str]) -> list[str]:
        if any(len(term) > 450 for term in terms):
            raise ValueError("A profile entry is too long.")
        return list(dict.fromkeys(term.strip() for term in terms if term.strip()))

    @model_validator(mode="after")
    def valid_links(self) -> ApplicantProfile:
        role_ids = [role.id for role in self.roles]
        evidence_ids = [bullet.id for role in self.roles for bullet in role.bullets]
        track_ids = [track.id for track in self.tracks]
        for items in (role_ids, evidence_ids, track_ids):
            if len(set(items)) != len(items):
                raise ValueError("Role, evidence and track identifiers must be unique.")
        if self.active_track_id is not None and self.active_track_id not in track_ids:
            raise ValueError("The selected career track does not exist.")
        if any(set(track.evidence_ids) - set(evidence_ids) for track in self.tracks):
            raise ValueError("A career track refers to missing evidence.")
        return self

    def active_evidence(self) -> set[str] | None:
        track = next((track for track in self.tracks if track.id == self.active_track_id), None)
        if track and track.evidence_ids:
            return set(track.evidence_ids)
        return None


class SearchPreferences(LocalModel):
    target_titles: list[str] = Field(default_factory=list, max_length=40)
    location: str = Field(default="", max_length=150)
    country: str = Field(default="US", max_length=20)
    include_remote: bool = True
    greenhouse_boards: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("greenhouse_boards")
    @classmethod
    def valid_boards(cls, boards: list[str]) -> list[str]:
        result = list(dict.fromkeys(board.strip().lower() for board in boards if board.strip()))
        if any(not re.fullmatch(r"[a-z0-9_-]{1,100}", board) for board in result):
            raise ValueError("Enter Greenhouse board names using letters, numbers, hyphens or underscores.")
        return result

    @field_validator("target_titles")
    @classmethod
    def valid_titles(cls, titles: list[str]) -> list[str]:
        if any(len(title) > 150 for title in titles):
            raise ValueError("A target title is too long.")
        return list(dict.fromkeys(title.strip() for title in titles if title.strip()))


_EMAIL = re.compile(r"[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
_PHONE = re.compile(r"(?<!\d)(?:\+?\d{1,3}[ .-])?\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}(?!\d)")
_DATE = re.compile(
    r"\b(?:(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+)?"
    r"(?:19|20)\d{2}\s*(?:[-–—]|to)\s*(?:(?:[A-Za-z]{3,9})\s+)?"
    r"(?:(?:19|20)\d{2}|present|current|now)\b", re.I,
)
_BULLET = re.compile(r"^\s*[•●▪◦*\-]\s*")
_SECTIONS = {
    "professional experience": "experience", "work experience": "experience",
    "employment history": "experience", "experience": "experience",
    "education": "education", "skills": "skills", "technical skills": "skills",
    "skills and certifications": "skills", "skills & certifications": "skills",
    "certifications": "certifications", "interests": "interests",
    "professional summary": "summary", "summary": "summary",
}


def suggest_profile(text: str) -> tuple[ApplicantProfile, list[str]]:
    """Offer conservative editable fields from source text, never invent roles."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return ApplicantProfile(), ["Add source text or enter your profile manually."]
    name = lines[0] if 2 <= len(lines[0].split()) <= 6 and len(lines[0]) <= 100 and not _EMAIL.search(lines[0]) else ""
    email = _EMAIL.search(text)
    phone = _PHONE.search(text)
    sections: dict[str, list[str]] = {}
    active = ""
    for line in lines:
        heading = re.sub(r"[:\s]+$", "", line.casefold())
        if heading in _SECTIONS:
            active = _SECTIONS[heading]
            sections.setdefault(active, [])
        elif active:
            sections[active].append(line)

    def terms(section: str, prefix: str) -> list[str]:
        values = []
        for line in sections.get(section, []):
            line = re.sub(rf"^{prefix}\s*:\s*", "", line, flags=re.I)
            values.extend(x.strip() for x in re.split(r"[,;•]", line) if 0 < len(x.strip()) <= 450)
        return values

    roles = []
    rows = sections.get("experience", [])
    for index, line in enumerate(rows):
        date = _DATE.search(line)
        if not date or index + 1 >= len(rows):
            continue
        company = line[:date.start()].strip(" -–|")
        title = rows[index + 1]
        if not company or _BULLET.match(title) or _DATE.search(title):
            continue
        bullets = []
        for item in rows[index + 2:]:
            if _DATE.search(item) and not _BULLET.match(item):
                break
            if _BULLET.match(item):
                bullets.append(EvidenceBullet(text=_BULLET.sub("", item)[:2000]))
            elif bullets and len(bullets[-1].text) + len(item) + 1 <= 2000:
                bullets[-1].text += " " + item
        if bullets:
            roles.append(ExperienceRole(company=company[:200], title=title[:200],
                                         dates=date.group()[:100], bullets=bullets[:30]))
    result = ApplicantProfile(name=name, email=email.group() if email else "",
                              phone=phone.group() if phone else "", roles=roles[:12],
                              skills=terms("skills", "Skills")[:120],
                              certifications=terms("certifications", "Certifications")[:40],
                              interests=terms("interests", "Interests")[:30])
    warnings = ["Review extracted details against the original document before saving."]
    if sections.get("experience") and not result.roles:
        warnings.append("Employment entries need manual review. The extracted text is available below.")
    return result, warnings
