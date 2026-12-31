"""Portable metadata for an immutable checked document."""
from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from .profile import LocalModel


class DocumentVersion(LocalModel):
    schema_version: Literal[1] = 1
    kind: Literal["resume", "cover_letter"] = "resume"
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    job_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    profile_revision: int = Field(ge=0)
    relative_path: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    created_at: datetime
    checks: dict

    @model_validator(mode="after")
    def valid_artifact(self):
        filename = "CoverLetter.pdf" if self.kind == "cover_letter" else "Resume.pdf"
        if self.relative_path != f"documents/{self.id}/{filename}" or self.checks.get("pdf_sha256") != self.sha256:
            raise ValueError("The saved document metadata is inconsistent.")
        return self
