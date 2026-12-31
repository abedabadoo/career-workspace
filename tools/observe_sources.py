"""Independent daily comparison of public board identities against discovery adapters."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

import httpx

from career_core.discovery import provider_for


BOARDS = {
    "greenhouse": ["cloudflare", "datadog", "reddit", "gitlab", "anthropic", "stripe", "coinbase", "discord",
                   "figma", "airbnb", "dropbox", "doordash", "instacart", "plaid", "brex", "duolingo", "asana",
                   "roblox", "twilio", "elastic", "mongodb", "hubspot", "pinterest", "affirm", "wayfair",
                   "fivetran", "lattice", "betterup", "sentinelone", "okta", "weave", "intercom", "gusto"],
    "lever": ["zoox", "spotify", "netflix", "scaleai", "vercel", "palantir", "aurora"],
    "ashby": ["Ashby", "linear", "ramp", "notion", "openai", "perplexity", "deel", "retool", "rippling", "mercury", "cursor", "airtable"],
}


def comparison(task):
    provider, board = task
    outcome = {"provider": provider, "board": board}
    try:
        with httpx.Client(timeout=15, trust_env=False, follow_redirects=False) as client:
            if provider == "greenhouse":
                direct = client.get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs")
                direct.raise_for_status()
                expected = {f"greenhouse:{board.lower()}:{item['id']}" for item in direct.json()["jobs"] if "id" in item}
            elif provider == "lever":
                expected = set()
                for offset in range(0, 5000, 100):
                    direct = client.get(f"https://api.lever.co/v0/postings/{board}", params={"mode": "json", "limit": 100, "skip": offset})
                    direct.raise_for_status()
                    rows = direct.json()
                    expected.update(f"lever:{board.lower()}:{UUID(item['id'])}" for item in rows)
                    if len(rows) < 100:
                        break
                else:
                    return outcome | {"status": "reference_incomplete"}
            else:
                direct = client.get(f"https://api.ashbyhq.com/posting-api/job-board/{board}")
                direct.raise_for_status()
                expected = set()
                for item in direct.json()["jobs"]:
                    url = urlsplit(item["jobUrl"])
                    if url.hostname != "jobs.ashbyhq.com":
                        raise ValueError("Unexpected reference posting URL")
                    _, account, identifier = url.path.rstrip("/").split("/")
                    if account.lower() != board.lower():
                        raise ValueError("Unexpected reference board")
                    expected.add(f"ashby:{board.lower()}:{UUID(identifier)}")
            if not expected:
                return outcome | {"status": "empty", "visible": 0}
            result = provider_for(client, provider).search(board)
            jobs = list(result.jobs)
            while result.next_cursor and len(jobs) < 5000 and result.status == "partial":
                following = provider_for(client, provider).search(board, cursor=result.next_cursor)
                jobs.extend(following.jobs)
                if following.next_cursor == result.next_cursor:
                    result = following
                    break
                result = following
            actual = {item.provider_id for item in jobs}
            return outcome | {"status": result.status, "visible": len(expected), "matched": len(expected & actual),
                              "adapter_count": len(actual), "duplicates": len(jobs) - len(actual)}
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        return outcome | {"status": "unavailable", "reason": type(exc).__name__}


def observe():
    tasks = [(provider, board) for provider, boards in BOARDS.items() for board in boards]
    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(comparison, tasks))
    completed = [item for item in results if item["status"] == "checked" and item.get("visible", 0)]
    visible = sum(item["visible"] for item in completed)
    matched = sum(item["matched"] for item in completed)
    return {"observed": datetime.now(timezone.utc).isoformat(), "attempted": len(results),
            "successful": len(completed), "visible": visible, "matched": matched,
            "coverage": round(100 * matched / visible, 2) if visible else None, "boards": results}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("source-observation.json"))
    args = parser.parse_args()
    report = observe()
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "boards"}))
