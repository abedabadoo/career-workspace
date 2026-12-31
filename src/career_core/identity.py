"""Verified public provider posting identity."""
import re
from urllib.parse import urlsplit
from uuid import UUID


def greenhouse_opening(board, internal_job_id):
    board = str(board or "")
    internal = str(internal_job_id or "")
    if re.fullmatch(r"[A-Za-z0-9_-]{1,100}", board) and re.fullmatch(r"\d{1,20}", internal):
        return f"greenhouse:{board.lower()}:{internal}"
    return None


def uuid_opening(provider: str, board: str, identifier: str) -> str | None:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", board) or not re.fullmatch(r"[0-9a-fA-F-]{36}", identifier):
        return None
    try:
        parsed = UUID(identifier)
    except ValueError:
        return None
    return f"{provider}:{board.lower()}:{parsed}"


def provider_identity(job: dict) -> str | None:
    """Use a recognized public provider route; never infer from a requisition alone."""
    for key in ("url", "apply_url", "source_url"):
        try:
            parts = urlsplit(str(job.get(key) or ""))
            if parts.scheme not in {"http", "https"} or parts.username or parts.password:
                continue
            host = (parts.hostname or "").lower()
            if host in {"boards.greenhouse.io", "job-boards.greenhouse.io"}:
                match = re.fullmatch(r"/([A-Za-z0-9_-]{1,100})/(?:jobs/)?(\d{1,20})/?", parts.path)
                if match:
                    return f"greenhouse:{match[1].lower()}:{match[2]}"
            elif host in {"jobs.lever.co", "jobs.eu.lever.co", "jobs.ashbyhq.com"}:
                match = re.fullmatch(
                    r"/([A-Za-z0-9_-]{1,100})/([0-9a-fA-F-]{36})(?:/apply)?/?", parts.path
                )
                if match:
                    provider = "ashby" if host == "jobs.ashbyhq.com" else "lever"
                    return uuid_opening(provider, match[1], match[2])
            elif host in {"linkedin.com", "www.linkedin.com"}:
                match = re.fullmatch(r"/(?:comm/)?jobs/view/(?:[^/]+-)?(\d{1,20})/?", parts.path)
                if match:
                    return f"linkedin:{match[1]}"
        except ValueError:
            continue
    source = job.get("source")
    board, public_id = str(job.get("ats_board") or ""), str(job.get("public_job_id") or "")
    if source == "greenhouse":
        return greenhouse_opening(board, public_id)
    if source in {"lever", "lever-eu", "ashby"}:
        return uuid_opening("lever" if source == "lever-eu" else source, board, public_id)
    return None
