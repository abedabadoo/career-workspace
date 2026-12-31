"""Install a selected pinned model in an isolated acceptance workspace."""
import argparse
from pathlib import Path
import time

from career_core.workspace import Workspace
from career_workspace.model_manager import ModelManager, ModelSelection


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--model", required=True)
    parser.add_argument("--backend", default="cpu")
    args = parser.parse_args()
    manager = ModelManager(Workspace(args.workspace))
    try:
        selection = ModelSelection(model_id=args.model, backend=args.backend)
        manager.install(selection)
        deadline = time.monotonic() + 25 * 60
        last_report = 0
        while manager.task.status == "running" and time.monotonic() < deadline:
            if time.monotonic() - last_report >= 20:
                print(manager.task.stage, manager.task.transferred, manager.task.total, flush=True)
                last_report = time.monotonic()
            time.sleep(1)
        if manager.task.status != "completed":
            raise SystemExit(manager.task.error or "Model preparation did not complete within the allotted time.")
    finally:
        manager.close()
