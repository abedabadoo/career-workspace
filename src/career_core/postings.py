"""Normalized posting identity and truthful date provenance."""
from __future__ import annotations

from datetime import datetime, timezone
import ipaddress
import re
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import Field, field_validator, model_validator

from .identity import provider_identity
from .profile import LocalModel
from .priorities import passages
from .requirement_extraction import extract


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def public_posting_url(value: str) -> str:
    try:
        parts = urlsplit(value.strip())
        host = parts.hostname or ""
        port = parts.port
    except ValueError as exc:
        raise ValueError("Enter a valid public job posting URL.") from exc
    if (parts.scheme not in {"http", "https"} or not host or parts.username or parts.password
            or any(ord(char) < 33 for char in value) or port not in (None, 80, 443)):
        raise ValueError("Enter a public HTTP or HTTPS job posting URL.")
    host = host.rstrip(".").lower()
    if host in {"localhost", "localhost.localdomain"} or host.endswith((".local", ".internal")):
        raise ValueError("Use a public employer job posting URL.")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if "." not in host or re.fullmatch(r"[0-9.]+", host):
            raise ValueError("Use a public employer job posting URL.") from None
    else:
        if not address.is_global:
            raise ValueError("Use a public employer job posting URL.")
    return urlunsplit((parts.scheme, parts.netloc, parts.path or "/", parts.query, ""))


def canonical_url(url: str) -> str:
    parts = urlsplit(public_posting_url(url))
    host = (parts.hostname or "").lower().removeprefix("www.")
    if ":" in host:
        host = f"[{host}]"
    if parts.port and parts.port != (443 if parts.scheme == "https" else 80):
        host += f":{parts.port}"
    path = re.sub("/+", "/", parts.path).rstrip("/") or "/"
    tracking = {"trk", "trackingid", "gh_src", "lever-source", "referral"}
    query = sorted((key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
                   if not key.lower().startswith("utm_") and key.lower() not in tracking)
    return urlunsplit((parts.scheme, host, path, urlencode(query), ""))


class JobPosting(LocalModel):
    url: str = Field(min_length=1, max_length=3000)
    company: str = Field(min_length=1, max_length=250)
    title: str = Field(min_length=1, max_length=250)
    location: str = Field(default="", max_length=300)
    location_countries: list[str] = Field(default_factory=list, max_length=10)
    workplace_type: Literal["remote", "hybrid", "on-site", "unspecified"] = "unspecified"
    description: str = Field(default="", max_length=40000)
    source: str = Field(default="manual", max_length=50)
    ats_board: str = Field(default="", max_length=100)
    public_job_id: str = Field(default="", max_length=100)
    provider_id: str | None = Field(default=None, max_length=250)
    company_name_verified: bool = True
    posted_at: datetime | None = None
    date_source: Literal["unknown", "user_reported", "first_published", "last_published", "provider_reported"] = "unknown"
    date_checked_at: datetime | None = None
    updated_at: datetime | None = None
    first_seen_at: datetime = Field(default_factory=utc_now)
    source_urls: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("url")
    @classmethod
    def valid_url(cls, value: str) -> str:
        return public_posting_url(value)

    @field_validator("source_urls")
    @classmethod
    def valid_links(cls, values: list[str]) -> list[str]:
        if any(len(value) > 3000 for value in values):
            raise ValueError("A posting URL is too long.")
        return list(dict.fromkeys(public_posting_url(value) for value in values))

    @field_validator("location_countries")
    @classmethod
    def valid_countries(cls, values: list[str]) -> list[str]:
        return list(dict.fromkeys(value[:100].strip() for value in values if value.strip()))

    @field_validator("posted_at", "date_checked_at", "updated_at", "first_seen_at")
    @classmethod
    def timezone_present(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return value
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def verify_identity(self) -> JobPosting:
        self.provider_id = provider_identity(self.model_dump())
        if self.posted_at is not None and self.posted_at > utc_now():
            self.posted_at = None
        if self.posted_at is None:
            self.date_source = "unknown"
        elif self.date_source == "unknown":
            self.date_source = "user_reported" if self.source == "manual" else "provider_reported"
        self.source_urls = list(dict.fromkeys([self.url, *self.source_urls]))[:20]
        return self

    @property
    def canonical(self) -> str:
        return canonical_url(self.url)


def requirements(description: str) -> list[dict]:
    """Show source-grounded requirements from the reused deterministic extractor."""
    result = extract(passages(description[:40000]))
    return [{"label": item.label, "source": item.source, "section": item.section} for item in result[:30]]
