"""Independent daily comparison of public board identities against discovery adapters."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import argparse
import json
from pathlib import Path

import httpx

from career_core.discovery import provider_for
from career_core.identity import provider_identity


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
                direct = client.get(f"https://api.lever.co/v0/postings/{board}", params={"mode": "json", "limit": 100, "skip": 0})
                direct.raise_for_status()
                expected = {provider_identity({"url": item.get("hostedUrl", "")}) for item in direct.json()}
            else:
                direct = client.get(f"https://api.ashbyhq.com/posting-api/job-board/{board}")
                direct.raise_for_status()
                expected = {provider_identity({"url": item.get("jobUrl", "")}) for item in direct.json()["jobs"]}
            expected.discard(None)
            if not expected:
                return outcome | {"status": "empty", "visible": 0}
            result = provider_for(client, provider).search(board)
            actual = {item.provider_id for item in result.jobs}
            return outcome | {"status": result.status, "visible": len(expected), "matched": len(expected & actual), "adapter_count": len(actual)}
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
