"""Combine unique dated public-source observations into consecutive release windows."""
import argparse
from datetime import date, timedelta
import json
from pathlib import Path


def summarize(reports):
    daily = {}
    for report in reports:
        key = date.fromisoformat(report["observed"][:10])
        if key not in daily or report["observed"] > daily[key]["observed"]:
            daily[key] = report
    windows = []
    for first in sorted(daily):
        days = [daily.get(first + timedelta(days=offset)) for offset in range(7)]
        if any(day is None for day in days):
            continue
        boards = [board for day in days for board in day["boards"] if board["status"] == "checked" and board.get("visible")]
        employers = {board["board"].lower() for board in boards}
        visible = sum(board["visible"] for board in boards)
        matched = sum(board.get("matched", 0) for board in boards)
        duplicates = sum(board.get("duplicates", 0) for board in boards)
        adapter_count = sum(board.get("adapter_count", 0) for board in boards)
        duplicate_known = all("duplicates" in board for board in boards)
        coverage = matched / visible if visible else 0
        leakage = duplicates / adapter_count if adapter_count and duplicate_known else None
        windows.append({"start": first.isoformat(), "end": (first + timedelta(days=6)).isoformat(),
                        "employers": len(employers), "visible": visible, "coverage": round(coverage, 4),
                        "duplicates": leakage, "successful_board_cycles": len(boards),
                        "pass": len(employers) >= 30 and visible >= 150 and coverage >= .95 and leakage is not None and leakage < .01})
    accepted = any(left["pass"] and right["pass"] and date.fromisoformat(right["start"]) > date.fromisoformat(left["end"])
                   for left in windows for right in windows)
    return {"unique_days": len(daily), "required_days": 14, "accepted": accepted, "windows": windows,
            "daily": [{key: report[key] for key in ("observed", "attempted", "successful", "coverage")} for _, report in sorted(daily.items())]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    summary = summarize([json.loads(path.read_text(encoding="utf-8")) for path in args.directory.rglob("source-observation.json")])
    output = json.dumps(summary, indent=2)
    if args.output:
        args.output.write_text(output + "\n", encoding="utf-8")
    print(output)
