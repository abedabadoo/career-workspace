"""Versioned source snapshots and editable resume drafts."""
from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import uuid4

from pydantic import Field, field_validator, model_validator

from career_core.fit import RequirementMatch
from career_core.postings import public_posting_url, utc_now
from career_core.profile import ApplicantProfile, LocalModel


Workflow = Literal["professional", "quick_part_time"]
WritingMode = Literal["inspiration", "rewrite", "verified"]
PageSize = Literal["letter", "a4"]


def new_id() -> str:
    return uuid4().hex


class ResumeSettings(LocalModel):
    workflow: Workflow = "professional"
    mode: WritingMode = "inspiration"
    page_size: PageSize = "letter"
    page_limit: Literal[1, 2] = 1
    export_folder: str = Field(default="", max_length=1000)
    auto_enabled: bool = False
    auto_threshold: int = Field(default=80, ge=0, le=100)
    auto_limit: int = Field(default=3, ge=1, le=12)
    auto_on_battery: bool = False
    auto_idle_only: bool = True

    @model_validator(mode="after")
    def valid_mode(self):
        if self.workflow == "quick_part_time" and self.mode == "inspiration":
            raise ValueError("Quick Part-Time uses verified or rewritten experience.")
        return self


class ResumeTarget(LocalModel):
    job_id: str | None = Field(default=None, max_length=80)
    company: str = Field(default="", max_length=250)
    title: str = Field(default="", max_length=250)
    location: str = Field(default="", max_length=300)
    url: str = Field(default="", max_length=3000)
    description: str = Field(default="", max_length=40000)

    @field_validator("url")
    @classmethod
    def valid_url(cls, value: str) -> str:
        return public_posting_url(value) if value else ""

    @property
    def named(self) -> bool:
        return bool(self.company and self.title)


class DraftPriority(LocalModel):
    match: RequirementMatch
    enabled: bool = True


class DraftBullet(LocalModel):
    id: str = Field(default_factory=new_id, pattern=r"^[0-9a-f]{32}$")
    role_id: str | None = Field(default=None, max_length=80)
    text: str = Field(min_length=1, max_length=2000)
    evidence_ids: list[str] = Field(default_factory=list, max_length=12)
    origin: Literal["source", "rewrite", "example", "manual"] = "manual"
    included: bool = False


class DraftSkill(LocalModel):
    id: str = Field(default_factory=new_id, pattern=r"^[0-9a-f]{32}$")
    text: str = Field(min_length=1, max_length=450)
    origin: Literal["source", "example", "manual"] = "manual"
    included: bool = False


class PreviewResult(LocalModel):
    revision: int = Field(ge=1)
    status: Literal["ready", "overflow", "error"]
    message: str = ""
    sha256: str | None = None
    checks: dict = Field(default_factory=dict)


class ResumeDraft(LocalModel):
    schema_version: Literal[1] = 1
    id: str = Field(default_factory=new_id, pattern=r"^[0-9a-f]{32}$")
    revision: int = Field(default=1, ge=1)
    profile_revision: int = Field(ge=0)
    source: ApplicantProfile
    target: ResumeTarget
    workflow: Workflow
    mode: WritingMode
    page_size: PageSize
    page_limit: Literal[1, 2]
    input_key: str
    priorities: list[DraftPriority] = Field(default_factory=list, max_length=80)
    bullets: list[DraftBullet] = Field(default_factory=list, max_length=420)
    skills: list[DraftSkill] = Field(default_factory=list, max_length=160)
    included_roles: list[str] = Field(default_factory=list, max_length=12)
    summary: str = Field(default="", max_length=700)
    summary_origin: Literal["source", "manual"] = "source"
    built: bool = False
    automatic: bool = False
    automatic_attempts: int = Field(default=0, ge=0, le=3)
    writer: str = "offline"
    notes: list[str] = Field(default_factory=list)
    preview: PreviewResult | None = None
    saved_version_id: str | None = None
    saved_fingerprint: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def valid_draft(self):
        if self.workflow == "quick_part_time" and self.mode == "inspiration":
            raise ValueError("Quick Part-Time uses verified or rewritten experience.")
        roles = {role.id for role in self.source.roles}
        if set(self.included_roles) - roles or len(set(self.included_roles)) != len(self.included_roles):
            raise ValueError("Choose existing experience entries.")
        if any(bullet.role_id is not None and bullet.role_id not in roles for bullet in self.bullets):
            raise ValueError("A draft statement refers to an unknown experience entry.")
        identifiers = [priority.match.requirement.id for priority in self.priorities]
        identifiers.extend(bullet.id for bullet in self.bullets)
        identifiers.extend(skill.id for skill in self.skills)
        if len(identifiers) != len(set(identifiers)):
            raise ValueError("Draft entries must have unique identifiers.")
        return self


class DraftRequest(LocalModel):
    expected_revision: int = Field(ge=0)
    target: ResumeTarget = Field(default_factory=ResumeTarget)
    workflow: Workflow = "professional"
    mode: WritingMode = "inspiration"
    page_size: PageSize = "letter"
    page_limit: Literal[1, 2] = 1
    reuse: bool = True

    @model_validator(mode="after")
    def valid_mode(self):
        if self.workflow == "quick_part_time" and self.mode == "inspiration":
            raise ValueError("Quick Part-Time uses verified or rewritten experience.")
        return self


class PriorityEdit(LocalModel):
    id: str = Field(min_length=1, max_length=80)
    label: str = Field(min_length=1, max_length=250)
    enabled: bool = True


class BulletEdit(LocalModel):
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    role_id: str | None = Field(default=None, max_length=80)
    text: str = Field(min_length=1, max_length=2000)
    included: bool


class SkillEdit(LocalModel):
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    text: str = Field(min_length=1, max_length=450)
    included: bool


class DraftEdits(LocalModel):
    expected_revision: int = Field(ge=1)
    priorities: list[PriorityEdit] | None = Field(default=None, max_length=80)
    bullets: list[BulletEdit] | None = Field(default=None, max_length=420)
    skills: list[SkillEdit] | None = Field(default=None, max_length=160)
    included_roles: list[str] | None = Field(default=None, max_length=12)
    summary: str | None = Field(default=None, max_length=700)
    page_size: PageSize | None = None
    page_limit: Literal[1, 2] | None = None
    mode: WritingMode | None = None
