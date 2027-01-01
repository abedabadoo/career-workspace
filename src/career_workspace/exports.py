"""Checked PDF export, destination selection and recoverable local copies."""
from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from career_core.postings import utc_now
from career_core.workspace import RevisionConflict, Workspace, WorkspaceError
from .draft_store import file_digest


_WINDOWS_NAMES = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def folder_name(value: str, fallback: str = "Resume") -> str:
    name = re.sub(r"[<>:\"/\\|?*\x00-\x1f]", " ", value)
    name = re.sub(r"\s+", " ", name).strip(" .")[:90].rstrip(" .") or fallback
    if name.split(".", 1)[0].upper() in _WINDOWS_NAMES:
        name = "_" + name
    return name


def suggested_path(workspace: Workspace, document_id: str, root: str = "") -> Path:
    document = workspace.document(document_id)
    target = document["checks"].get("target") or {}
    if not target and document["job_id"]:
        job = workspace.job(document["job_id"])
        target = {"company": job["company"], "title": job["title"]}
    company, title = str(target.get("company", "")), str(target.get("title", ""))
    label = " - ".join(part for part in (company, title) if part.strip())
    folder = folder_name(label, "General resume")
    if document["job_id"]:
        duplicates = [job for job in workspace.jobs(include_removed=True) if job["company"].casefold() == company.casefold()
                      and job["title"].casefold() == title.casefold() and job["id"] != document["job_id"]]
        if duplicates:
            folder += " - " + document["job_id"][:8]
    downloads = Path.home() / "Downloads"
    legacy = downloads / "Career Workspace Docs"
    default = legacy if legacy.is_dir() else downloads / "RoleTenon Docs"
    base = Path(root).expanduser() if root else default
    if not base.is_absolute():
        raise WorkspaceError("Choose an absolute document folder in Settings.")
    return base / folder / ("CoverLetter.pdf" if document["kind"] == "cover_letter" else "Resume.pdf")


def _destination(value: str) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute() or ".." in path.parts or path.suffix.casefold() != ".pdf":
        raise WorkspaceError("Choose an absolute destination ending in .pdf.")
    if path.is_symlink() or path.is_junction():
        raise WorkspaceError("Choose a regular PDF file destination.")
    parent = path.parent.resolve()
    parent.mkdir(parents=True, exist_ok=True)
    return parent / path.name


def _copy_exclusive(staged: Path, destination: Path):
    try:
        # A hard link provides an atomic no-overwrite commit on common local
        # filesystems. Removable filesystems may require the exclusive copy.
        os.link(staged, destination)
        return
    except FileExistsError as exc:
        raise RevisionConflict("A PDF already exists at this location. Choose a new filename or confirm replacement.") from exc
    except OSError:
        created = False
        try:
            with destination.open("xb") as target, staged.open("rb") as source:
                created = True
                shutil.copyfileobj(source, target)
                target.flush()
                os.fsync(target.fileno())
        except FileExistsError as exc:
            raise RevisionConflict("A PDF already exists at this location. Choose a new filename or confirm replacement.") from exc
        except Exception:
            if created:
                destination.unlink(missing_ok=True)
            raise


def export_pdf(workspace: Workspace, document_id: str, value: str, *, overwrite: bool = False) -> dict:
    source = workspace.document_path(document_id)
    document = workspace.document(document_id)
    try:
        destination = _destination(value)
        if destination.resolve() == source.resolve():
            raise WorkspaceError("Choose an external location for the exported PDF.")
        if destination.exists():
            if not destination.is_file() or destination.is_symlink():
                raise WorkspaceError("The selected PDF destination is not a regular file.")
            same = file_digest(destination) == document["sha256"]
            if not same and not overwrite:
                raise RevisionConflict("A PDF already exists at this location. Choose a new filename or confirm replacement.")
        else:
            same = False
        if not same:
            staged = None
            try:
                with tempfile.NamedTemporaryFile(prefix=".resume-", dir=destination.parent, delete=False) as temporary:
                    staged = Path(temporary.name)
                    with source.open("rb") as stream:
                        shutil.copyfileobj(stream, temporary)
                    temporary.flush()
                    os.fsync(temporary.fileno())
                if file_digest(staged) != document["sha256"]:
                    raise WorkspaceError("The saved PDF changed while being exported. Reopen the checked version.")
                if overwrite:
                    os.replace(staged, destination)
                else:
                    _copy_exclusive(staged, destination)
            finally:
                if staged is not None:
                    staged.unlink(missing_ok=True)
        timestamp = utc_now().isoformat()
        with workspace.connection() as db, db:
            db.execute("INSERT INTO document_exports VALUES (?,?,?,?) ON CONFLICT(document_id,path) DO UPDATE SET sha256=excluded.sha256,exported_at=excluded.exported_at",
                       (document_id, str(destination), document["sha256"], timestamp))
        return {"path": str(destination), "sha256": document["sha256"], "available": True, "exported_at": timestamp}
    except (OSError, ValueError) as exc:
        if isinstance(exc, WorkspaceError):
            raise
        raise WorkspaceError("The PDF could not be exported. Choose another writable folder.") from exc


def export_records(workspace: Workspace, document_id: str) -> list[dict]:
    workspace.document(document_id)
    with workspace.connection() as db:
        records = [dict(row) for row in db.execute("SELECT path,sha256,exported_at FROM document_exports WHERE document_id=? ORDER BY exported_at DESC", (document_id,))]
    for record in records:
        path = Path(record["path"])
        try:
            record["available"] = path.is_file() and not path.is_symlink() and file_digest(path) == record["sha256"]
        except OSError:
            record["available"] = False
    return records


def open_document_folder(workspace: Workspace, document_id: str):
    records = export_records(workspace, document_id)
    available = next((Path(record["path"]) for record in records if record["available"]), None)
    folder = (available or workspace.document_path(document_id)).parent
    try:
        if sys.platform == "win32":
            os.startfile(str(folder))
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(folder)])
    except OSError as exc:
        raise WorkspaceError("The document folder could not be opened.") from exc
