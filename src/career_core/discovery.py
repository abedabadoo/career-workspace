"""An explicit, read-only Greenhouse board connector."""
from __future__ import annotations

from dataclasses import dataclass, field
from html import unescape
from html.parser import HTMLParser
import re
from datetime import datetime

import httpx

from .identity import greenhouse_opening
from .postings import JobPosting


_BOARD = re.compile(r"^[A-Za-z0-9_-]{1,100}$")
_BASE = "https://boards-api.greenhouse.io/v1/boards/"
_MAX_BYTES = 20 * 1024 * 1024
_MAX_JOBS = 500


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden += 1
        elif tag in {"br", "p", "div", "li", "h1", "h2", "h3", "h4"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style"} and self.hidden:
            self.hidden -= 1
        elif tag in {"p", "div", "li", "h1", "h2", "h3", "h4"}:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def description_text(value: str) -> str:
    parser = _Text()
    parser.feed(unescape(value[:200000]))
    return "\n".join(line.strip() for line in "".join(parser.parts).splitlines() if line.strip())[:40000]


def _date(value) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


@dataclass
class SourceResult:
    board: str
    status: str
    message: str
    jobs: list[JobPosting] = field(default_factory=list)
    checked: int = 0
    invalid: int = 0


class GreenhouseProvider:
    def __init__(self, client: httpx.Client):
        self.client = client

    def search(self, board: str) -> SourceResult:
        board = board.strip()
        if not _BOARD.fullmatch(board):
            raise ValueError("Enter a valid Greenhouse board name.")
        try:
            response = self.client.get(_BASE + board + "/jobs", params={"content": "true"})
            if response.status_code in {401, 403, 429}:
                return SourceResult(board, "blocked", "The job board limited or denied this request.")
            if response.status_code == 404:
                return SourceResult(board, "unavailable", "This public job board could not be found.")
            response.raise_for_status()
            if len(response.content) > _MAX_BYTES:
                return SourceResult(board, "partial", "The response exceeded the initial safety limit.")
            rows = response.json()["jobs"]
            if not isinstance(rows, list):
                raise ValueError
        except (httpx.HTTPError, KeyError, TypeError, ValueError):
            return SourceResult(board, "error", "The job board could not be read. Try again later.")

        company = ""
        if any(isinstance(row, dict) and not row.get("company_name") for row in rows):
            try:
                metadata = self.client.get(_BASE + board)
                if metadata.is_success and len(metadata.content) <= _MAX_BYTES:
                    company = str(metadata.json().get("name") or "").strip()[:250]
            except (httpx.HTTPError, TypeError, ValueError):
                pass
        result = SourceResult(board, "checked", "Search completed.", checked=min(len(rows), _MAX_JOBS))
        for row in rows[:_MAX_JOBS]:
            if not isinstance(row, dict):
                result.invalid += 1
                continue
            identifier = str(row.get("id") or "")
            if not re.fullmatch(r"\d{1,20}", identifier):
                result.invalid += 1
                continue
            reported_company = str(row.get("company_name") or company).strip()[:250]
            location = row.get("location")
            location = location.get("name", "") if isinstance(location, dict) else str(location or "")
            try:
                job = JobPosting(
                    url=str(row.get("absolute_url") or ""),
                    company=reported_company or board,
                    company_name_verified=bool(reported_company),
                    title=str(row.get("title") or "")[:250],
                    location=str(location)[:300],
                    description=description_text(str(row.get("content") or "")),
                    source="greenhouse", ats_board=board.lower(), public_job_id=identifier,
                    posted_at=_date(row.get("first_published") or row.get("first_published_at")),
                    updated_at=_date(row.get("updated_at")),
                )
            except ValueError:
                result.invalid += 1
                continue
            if job.provider_id != greenhouse_opening(board, identifier):
                result.invalid += 1
                continue
            result.jobs.append(job)
        if len(rows) > _MAX_JOBS or result.invalid:
            result.status = "partial"
            result.message = "Available postings were kept. Some records were outside the initial scan limits or incomplete."
        return result
