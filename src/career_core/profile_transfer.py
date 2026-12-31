"""Inspect explicitly selected profile exports without opening another app's workspace."""
from __future__ import annotations

import json
import re

from .profile import ApplicantProfile, EducationEntry, EvidenceBullet, ExperienceRole, new_id
from .workspace import EDITION, Workspace


def _object(value):
    if not isinstance(value, dict):
        raise ValueError("Profile entries must be objects.")
    return value


def _text(value):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("Profile text fields must be strings.")
    return value.strip()


def _array(value):
    if not isinstance(value, list):
        raise ValueError("Profile list fields must be arrays.")
    return value


def _terms(value):
    if isinstance(value, str):
        return [part.strip() for part in re.split(r"[;\n]|,(?![^()]*\))", value) if part.strip()]
    return [_text(item) for item in _array(value) if _text(item)]


def _dates(row):
    return _text(row.get("dates")) or " - ".join(filter(None, (_text(row.get("start")), _text(row.get("end")))))


def _bullet(value):
    if isinstance(value, str):
        return EvidenceBullet(text=value)
    row = _object(value)
    return EvidenceBullet(id=_text(row.get("id")) or new_id(), text=_text(row.get("text")),
                          confirmed=row.get("confirmed", True))


def _contact(data):
    values = {key: _text(data.get(key)) for key in ("email", "phone", "location", "linkedin")}
    for part in _text(data.get("contact")).split("|"):
        value = part.strip()
        if not value:
            continue
        if "linkedin.com" in value.casefold():
            key = "linkedin"
        elif "@" in value:
            key = "email"
        elif re.fullmatch(r"[+\d().\s-]{7,30}", value):
            key = "phone"
        else:
            key = "location"
        if not values[key]:
            values[key] = value
    return values


def inspect_profile_json(content: bytes):
    try:
        data = _object(json.loads(content.decode("utf-8-sig")))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("Choose a valid UTF-8 profile JSON file.") from exc
    warnings = ["Review the imported profile before saving. No existing workspace was changed."]
    unassigned = []
    if data.get("edition") == EDITION and "payload" in data:
        profile, _, _, _ = Workspace._backup_data(content.decode("utf-8-sig"))
        warnings.append("Only the profile was imported. Use Settings to restore the other backup records.")
    elif "experience" in data or ("roles" in data and "contact" in data):
        role_key = "experience" if "experience" in data else "roles"
        roles = []
        for raw in _array(data[role_key]):
            row = _object(raw)
            items = row.get("facts", []) if role_key == "experience" else row.get("bullets", [])
            roles.append(ExperienceRole(id=_text(row.get("id")) or new_id(), company=_text(row.get("company")),
                title=_text(row.get("title")), dates=_dates(row), location=_text(row.get("location")),
                bullets=[_bullet(item) for item in _array(items)]))
        by_role = {role.id: role for role in roles}
        for raw in _array(data.get("facts", [])):
            row = _object(raw)
            bullet = _bullet(row)
            role = by_role.get(_text(row.get("role_id")))
            if role is not None:
                role.bullets.append(bullet)
            else:
                unassigned.append(bullet.text)
        education = []
        for raw in _array(data.get("education", [])):
            row = _object(raw)
            detail = _text(row.get("detail")) or ("GPA: " + _text(row["gpa"]) if row.get("gpa") else "")
            education.append(EducationEntry(institution=_text(row.get("institution")), degree=_text(row.get("degree")),
                                            dates=_dates(row), detail=detail))
        profile = ApplicantProfile(name=_text(data.get("name")) or " ".join(filter(None, (_text(data.get("first_name")), _text(data.get("last_name"))))),
            **_contact(data), availability=_text(data.get("availability")), roles=roles, education=education,
            skills=_terms(data.get("skills", [])), certifications=_terms(data.get("certifications", [])), interests=_terms(data.get("interests", [])))
        # Revalidate in case legacy supplemental facts exceeded the supported role limits.
        profile = ApplicantProfile.model_validate(profile.model_dump())
        if unassigned:
            warnings.append(f"{len(unassigned)} unassigned evidence entries are shown below for review. Assign them to a role where appropriate.")
    else:
        profile = ApplicantProfile.model_validate(data)
    preview = profile.model_dump_json(indent=2)
    if unassigned:
        preview += "\n\nUnassigned evidence:\n" + "\n".join(unassigned)
    return {"format": "profile-json", "text": preview, "profile": profile, "warnings": warnings}
