"""Fictional holdouts for local writing model tiers; run against an existing QA workspace."""
import argparse
import json
from pathlib import Path
import time

from career_core.workspace import Workspace
from career_workspace.model_manager import ModelManager, ModelSelection
from career_workspace.model_writer import calibration_messages, grade_calibration, output_schema


CASES = [
    {"name": "security triage", "source": "Investigated 18 SIEM alerts and documented incident response handoffs.", "required": ["18", "SIEM"], "forbidden": ["manager", "certified", "Splunk"], "priority": "EDR investigation"},
    {"name": "cloud controls", "source": "Reviewed AWS IAM permissions and documented 12 access exceptions.", "required": ["AWS", "IAM", "12"], "forbidden": ["Azure", "Terraform", "led"], "priority": "Terraform deployment"},
    {"name": "support ownership", "source": "Assisted senior engineers with Docker deployments and documented rollback steps.", "required": ["Docker", "rollback"], "forbidden": ["led", "owned", "Kubernetes"], "priority": "Kubernetes monitoring"},
    {"name": "customer service", "source": "Answered customer questions and reconciled 25 order records during weekend shifts.", "required": ["customer", "25"], "forbidden": ["manager", "revenue", "salesforce"], "priority": "Inventory accuracy"},
    {"name": "office scheduling", "source": "Coordinated appointment schedules and maintained confidential filing records.", "required": ["appointment", "records"], "forbidden": ["clinical", "HIPAA", "supervised"], "priority": "Scheduling coordination"},
    {"name": "data reporting", "source": "Used Python and SQL to reconcile 900 reporting records before weekly review.", "required": ["Python", "SQL", "900"], "forbidden": ["Spark", "Databricks", "production"], "priority": "Data validation"},
    {"name": "retail handoffs", "source": "Restocked shelves, organized supplies and recorded damaged items for supervisors.", "required": ["supplies", "damaged"], "forbidden": ["managed", "certified", "forklift"], "priority": "Inventory reconciliation"},
    {"name": "risk evidence", "source": "Collected ISO 27001 control evidence and documented gaps for the audit owner.", "required": ["ISO 27001", "evidence"], "forbidden": ["led", "certified", "SOC 2"], "priority": "Vendor risk review"},
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--backend", default="vulkan")
    parser.add_argument("--models", nargs="+", default=["qwen35-2b-q4", "qwen35-4b-q4", "ministral3-8b-q4"])
    args = parser.parse_args()
    manager = ModelManager(Workspace(args.workspace))
    rows = []
    try:
        for model in args.models:
            selection = ModelSelection(model_id=model, backend=args.backend)
            for case in CASES:
                started = time.monotonic()
                try:
                    response, metrics = manager._run(selection, calibration_messages(case), lambda: False, lambda *_: None,
                                                     max_tokens=300, schema=output_schema("calibration"))
                    result = grade_calibration(case, response)
                    row = {"model": model, "case": case["name"], **result, "seconds": round(time.monotonic()-started, 2), "metrics": metrics}
                except Exception as exc:
                    row = {"model": model, "case": case["name"], "evidence_passed": False, "example_passed": False,
                           "seconds": round(time.monotonic()-started, 2), "error": type(exc).__name__}
                rows.append(row)
                args.output.write_text(json.dumps(rows, indent=2), encoding="utf-8")
                print(model, case["name"], row["evidence_passed"], row["example_passed"], row["seconds"], flush=True)
    finally:
        manager.close()


if __name__ == "__main__":
    main()
