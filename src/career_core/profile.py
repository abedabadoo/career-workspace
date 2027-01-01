"""Neutral evidence, applicant profile and search preferences."""
from __future__ import annotations

import re
from typing import Literal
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

    def duplicate_roles(self) -> list[list[str]]:
        groups: dict[tuple[str, str, str], list[str]] = {}
        for role in self.roles:
            if not (role.company and role.title and role.dates):
                continue
            key = tuple(re.sub(r"[\s–—-]+", " ", value.casefold()).strip() for value in (role.company, role.title, role.dates))
            groups.setdefault(key, []).append(role.id)
        return [identifiers for identifiers in groups.values() if len(identifiers) > 1]


class SearchPreferences(LocalModel):
    target_titles: list[str] = Field(default_factory=list, max_length=40)
    location: str = Field(default="", max_length=150)
    country: str = Field(default="US", max_length=20)
    include_remote: bool = True
    open_to_relocation: bool = False
    workplace_preference: Literal["any", "remote", "hybrid", "on-site"] = "any"
    employment_preference: Literal["any", "full_time", "part_time", "contract", "internship"] = "any"
    commute_locations: list[str] = Field(default_factory=list, max_length=15)
    minimum_annual_usd: int | None = Field(default=None, ge=1, le=2000000)
    maximum_required_years: int | None = Field(default=None, ge=0, le=60)
    requires_sponsorship: bool = False
    desktop_notifications: bool = False
    minimum_fit: int = Field(default=40, ge=0, le=100)
    greenhouse_boards: list[str] = Field(default_factory=list, max_length=20)
    lever_boards: list[str] = Field(default_factory=list, max_length=20)
    lever_eu_boards: list[str] = Field(default_factory=list, max_length=20)
    ashby_boards: list[str] = Field(default_factory=list, max_length=20)
    monitoring_enabled: bool = False
    search_interval_minutes: int = Field(default=30, ge=10, le=1440)

    @field_validator("commute_locations")
    @classmethod
    def valid_commute_locations(cls, locations):
        if any(len(location) > 150 for location in locations):
            raise ValueError("A commute location is too long.")
        return list(dict.fromkeys(location.strip() for location in locations if location.strip()))

    @field_validator("greenhouse_boards", "lever_boards", "lever_eu_boards", "ashby_boards")
    @classmethod
    def valid_boards(cls, boards: list[str]) -> list[str]:
        result = []
        seen = set()
        for board in boards:
            board = board.strip()
            if board and board.casefold() not in seen:
                result.append(board)
                seen.add(board.casefold())
        if any(not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", board) for board in result):
            raise ValueError("Enter job board names using letters, numbers, hyphens or underscores.")
        return result

    @field_validator("target_titles")
    @classmethod
    def valid_titles(cls, titles: list[str]) -> list[str]:
        if any(len(title) > 150 for title in titles):
            raise ValueError("A target title is too long.")
        return list(dict.fromkeys(title.strip() for title in titles if title.strip()))


_EMAIL = re.compile(r"[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
_PHONE = re.compile(r"(?<!\d)(?:\+?\d{1,3}[ .-])?\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}(?!\d)")
_PROFESSIONAL_LINK = re.compile(r"(?:https?://)?(?:www\.)?(?:linkedin\.com/in|github\.com)/[\w./-]+", re.I)
_MONTH = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
_DATE_VALUE = rf"(?:(?:{_MONTH})\.?\s+)?(?:19|20)\d{{2}}(?:[-/](?:0?[1-9]|1[0-2])(?!\d))?"
_DATE = re.compile(
    rf"\b{_DATE_VALUE}\s*(?:[-–—]|to)\s*(?:{_DATE_VALUE}|present|current|now)\b", re.I,
)
_BULLET = re.compile(r"^\s*[•●▪◦*\-]\s*")
_ACTION_LINE = re.compile(r"^(?:managed|maintained|built|created|developed|designed|implemented|supported|handled|performed|led|analy[sz]ed|reviewed|assisted|coordinated|provided|trained|processed|documented|delivered|improved|operated|investigated|monitored|administered|configured|resolved|worked)\b", re.I)
_DEGREE_LINE = re.compile(r"\b(?:bachelor|master|associate degree|doctorate|Ph\.?D|B\.?S\.?|B\.?A\.?|M\.?S\.?|M\.?A\.?|MBA|diploma)\b", re.I)
_SECTIONS = {
    "professional experience": "experience", "work experience": "experience",
    "employment history": "experience", "experience": "experience",
    "education": "education", "skills": "skills", "technical skills": "skills",
    "skills and certifications": "combined", "skills & certifications": "combined",
    "skills, certifications & interests": "combined", "skills, certifications and interests": "combined",
    "skills & interests": "combined", "skills and interests": "combined",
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
    professional_link = _PROFESSIONAL_LINK.search("\n".join(lines[:12]))
    location = ""
    for line in lines[:8]:
        if not (_EMAIL.search(line) or _PHONE.search(line) or _PROFESSIONAL_LINK.search(line)):
            continue
        for piece in re.split(r"\s*[|·]\s*", line):
            if re.fullmatch(r"[A-Za-z][A-Za-z .'-]{1,60},\s*[A-Za-z][A-Za-z .'-]{1,50}(?:,\s*[A-Za-z][A-Za-z .'-]{1,40})?", piece.strip()):
                location = piece.strip()[:150]
                break
        if location:
            break
    sections: dict[str, list[str]] = {}
    active = ""
    for line in lines:
        heading = re.sub(r"[:\s]+$", "", line.casefold())
        if heading in _SECTIONS:
            active = _SECTIONS[heading]
            sections.setdefault(active, [])
        elif active:
            if active in {"combined", "skills", "certifications", "interests"}:
                labeled = re.match(r"^(skills|certifications?|interests?)\s*:\s*(.*)$", line, re.I)
                if labeled:
                    active = "certifications" if labeled[1].lower().startswith("certification") else "interests" if labeled[1].lower().startswith("interest") else "skills"
                    line = labeled[2]
                    sections.setdefault(active, [])
                    if not line:
                        continue
            sections[active].append(line)

    def terms(section: str, prefix: str) -> list[str]:
        values = []
        for line in sections.get(section, []):
            line = re.sub(rf"^{prefix}\s*:\s*", "", line, flags=re.I)
            values.extend(x.strip() for x in re.split(r"[,;•]", line) if 0 < len(x.strip()) <= 450)
        return values

    roles: list[ExperienceRole] = []
    rows = sections.get("experience", [])
    headers = []
    for index, line in enumerate(rows):
        date = _DATE.search(line)
        if not date or _BULLET.match(line):
            continue
        company = line[:date.start()].strip(" -–|")
        if company and index + 1 < len(rows):
            title = rows[index + 1]
            first, content_start = index, index + 2
        elif not company and index >= 2:
            company, title = rows[index - 2], rows[index - 1]
            first, content_start = index - 2, index + 1
        else:
            continue
        if not company or not title or _BULLET.match(company) or _BULLET.match(title) or _DATE.search(title):
            continue
        headers.append((first, content_start, company, title, date.group()))
    for index, (start, content_start, company, title, dates) in enumerate(headers):
        bullets = []
        role_location = ""
        title_parts = re.split(r"\s{2,}|\s+\|\s+", title.strip())
        if len(title_parts) > 1 and re.search(r",\s*[A-Za-z]", title_parts[-1]):
            role_location = title_parts[-1]
            title = " ".join(title_parts[:-1])
        limit = headers[index + 1][0] if index + 1 < len(headers) else len(rows)
        for item in rows[content_start:limit]:
            if _BULLET.match(item):
                bullets.append(EvidenceBullet(text=_BULLET.sub("", item)[:2000]))
            elif _ACTION_LINE.match(item) and len(item.split()) >= 4 and (not bullets or bullets[-1].text.endswith((".", "!"))):
                bullets.append(EvidenceBullet(text=item[:2000]))
            elif bullets and len(bullets[-1].text) + len(item) + 1 <= 2000:
                bullets[-1].text += " " + item
        if bullets:
            roles.append(ExperienceRole(company=company[:200], title=title[:200],
                                         dates=dates[:100], location=role_location[:150], bullets=bullets[:30]))

    education = []
    education_rows = sections.get("education", [])
    for index, line in enumerate(education_rows[:-1]):
        if _DEGREE_LINE.search(line):
            continue
        following = education_rows[index + 1]
        if not _DEGREE_LINE.search(following):
            continue
        dates = _DATE.search(line) or _DATE.search(following)
        institution = _DATE.sub("", line).strip(" -–|")
        degree = _DATE.sub("", following).strip(" -–|")
        if institution and degree:
            education.append(EducationEntry(institution=institution[:200], degree=degree[:200], dates=dates.group()[:100] if dates else ""))

    warnings = ["Review extracted details against the original document before saving."]
    provisional = ApplicantProfile(roles=roles[:12])
    duplicate_groups = provisional.duplicate_roles()
    if duplicate_groups:
        warnings.append("Some extracted entries have the same company, title and dates. Review and remove any duplicate roles before saving.")
    if sections.get("combined"):
        warnings.append("The combined skills section includes unlabeled text. Review the extracted source to place any missing skills, certifications or interests.")
    if education_rows and not education:
        warnings.append("Education details need manual review in the extracted source.")
    result = ApplicantProfile(name=name, email=email.group() if email else "",
                              phone=phone.group() if phone else "", location=location,
                              linkedin=professional_link.group() if professional_link else "", roles=roles[:12], education=education[:10],
                              skills=(terms("skills", "Skills") + terms("combined", "Skills"))[:120],
                              certifications=terms("certifications", "Certifications")[:40],
                              interests=terms("interests", "Interests")[:30])
    if sections.get("experience") and not result.roles:
        warnings.append("Employment entries need manual review. The extracted text is available below.")
    return result, warnings
