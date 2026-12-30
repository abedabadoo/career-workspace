"""Stable data contract for the verified document renderer."""
from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Evidence(Model):
    id: str
    text: str = Field(min_length=1, max_length=4000)
    role_id: str | None = None
    confirmed: bool = True


class Bullet(Model):
    id: str
    text: str = Field(min_length=1, max_length=2000)


class Role(Model):
    id: str
    company: str
    title: str
    dates: str
    location: str = ""
    bullets: list[Bullet] = Field(default_factory=list, max_length=30)


class Education(Model):
    institution: str
    dates: str = ""
    degree: str
    detail: str = ""


class Profile(Model):
    name: str = Field(min_length=1)
    contact: str
    roles: list[Role] = Field(default_factory=list, max_length=12)
    skills: list[str] = Field(default_factory=list)
    certifications: str = ""
    interests: str = ""
    education: list[Education] = Field(default_factory=list)
    facts: list[Evidence] = Field(default_factory=list)
    source: str = ""
    source_sha256: str = ""

    @model_validator(mode="after")
    def unique_ids(self):
        roles = [r.id for r in self.roles]
        ids = [b.id for r in self.roles for b in r.bullets] + [f.id for f in self.facts]
        if len(roles) != len(set(roles)) or len(ids) != len(set(ids)):
            raise ValueError("Role and evidence IDs must be unique")
        if any(f.role_id and f.role_id not in roles for f in self.facts):
            raise ValueError("Evidence refers to an unknown role")
        return self

    def evidence(self) -> dict[str, Evidence]:
        result = {b.id: Evidence(id=b.id, text=b.text, role_id=r.id)
                  for r in self.roles for b in r.bullets}
        result.update({f.id: f for f in self.facts})
        return result


class Candidate(Model):
    origin: Literal["source", "model-example", "offline-example", "edited-example"] = "source"
    parts: list[str] = Field(default_factory=list,max_length=2)
    id: str
    role_id: str
    slot_id: str
    text: str = Field(min_length=1, max_length=2000)
    evidence_ids: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    rationale: str = ""
    quality: float = Field(default=0.8, ge=0, le=1)
    needs_confirmation: bool = False

    @model_validator(mode="after")
    def parts_are_text(self):
        if self.parts and (len(self.parts)!=2 or self.text!=" ".join(self.parts)
                or any(len(p.split())<5 for p in self.parts)):
            raise ValueError("A split alternative must contain two complete statements matching its text")
        return self


class Template(Model):
    id: str = "public-letter-v1"
    page_width: float = 612
    page_height: float = 792
    margin_left: float = 40
    margin_right: float = 40
    margin_top: float = 40
    margin_bottom: float = 40
    body_size: float = 12
    leading: float = 13.2
    name_size: float = 32
    heading_size: float = 14
    heading_leading: float = 16
    section_gap: float = 10
    role_gap: float = 7
    bullet_gap: float = 2
    bullet_indent: float = 13
    bottom_tolerance: float = 13.2
    min_bullets_per_role: int = 2
