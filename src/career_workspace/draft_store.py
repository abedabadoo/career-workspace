"""Transactional storage for editable drafts and checked PDF previews."""
from __future__ import annotations

import hashlib
from pathlib import Path
import re
import shutil
import tempfile

from career_core.postings import utc_now
from career_core.workspace import RevisionConflict, Workspace, WorkspaceError
from resume_engine.editor_models import DraftEdits, DraftRequest, PreviewResult, ResumeDraft, ResumeSettings, ResumeTarget, new_id
from .editor_engine import analyze_draft, apply_edits, document_fingerprint, draft_input_key, identify_manual_target, review_items


def file_digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def local_directory(root: Path, *parts: str) -> Path:
    folder = root
    for part in parts:
        if not part or part in {".", ".."} or any(separator in part for separator in ("/", "\\")):
            raise WorkspaceError("Invalid local document location.")
        folder = folder / part
        folder.mkdir(mode=0o700, exist_ok=True)
        if folder.is_symlink() or folder.is_junction() or not folder.resolve().is_relative_to(root.resolve()):
            raise WorkspaceError("The document folder is not a safe local workspace folder.")
    return folder


def _draft_id(value: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{32}", value):
        raise WorkspaceError("Invalid resume draft identifier.")
    return value


class DraftStore:
    def __init__(self, workspace: Workspace):
        self.workspace = workspace

    def settings(self) -> ResumeSettings:
        return ResumeSettings.model_validate(self.workspace.setting("resume_settings", {}))

    def save_settings(self, settings: ResumeSettings):
        self.workspace.save_setting("resume_settings", settings.model_dump(mode="json"))

    @staticmethod
    def _read(db, identifier: str) -> ResumeDraft:
        row = db.execute("SELECT payload FROM resume_drafts WHERE id=?", (_draft_id(identifier),)).fetchone()
        if row is None:
            raise WorkspaceError("This resume draft could not be found.")
        return ResumeDraft.model_validate_json(row["payload"])

    def get(self, identifier: str) -> ResumeDraft:
        with self.workspace.connection() as db:
            return self._read(db, identifier)

    @staticmethod
    def _write(db, draft: ResumeDraft, expected_revision: int):
        changed = db.execute("UPDATE resume_drafts SET revision=?,payload=?,updated_at=? WHERE id=? AND revision=?",
                             (draft.revision, draft.model_dump_json(), draft.updated_at.isoformat(), draft.id, expected_revision)).rowcount
        if changed != 1:
            raise RevisionConflict("The resume draft changed. Reopen the current draft before continuing.")

    def list(self, *, job_id: str | None = None) -> list[dict]:
        where = " WHERE job_id=?" if job_id else ""
        with self.workspace.connection() as db:
            rows = db.execute("SELECT payload FROM resume_drafts" + where + " ORDER BY updated_at DESC LIMIT 200",
                              (job_id,) if job_id else ()).fetchall()
        drafts = [ResumeDraft.model_validate_json(row["payload"]) for row in rows]
        return [{"id": draft.id, "revision": draft.revision, "profile_revision": draft.profile_revision,
                 "target": draft.target.model_dump(mode="json", exclude={"description"}), "mode": draft.mode,
                 "workflow": draft.workflow, "built": draft.built, "automatic": draft.automatic,
                 "preview_status": draft.preview.status if draft.preview else None,
                 "saved_version_id": draft.saved_version_id, "updated_at": draft.updated_at.isoformat()} for draft in drafts]

    def _target(self, target: ResumeTarget) -> ResumeTarget:
        if not target.job_id:
            return identify_manual_target(target)
        posting = self.workspace.posting(target.job_id)
        return ResumeTarget(job_id=target.job_id, company=posting.company, title=posting.title,
                            location=posting.location, url=posting.url, description=posting.description)

    def create(self, request: DraftRequest, model_id: str = "none", *, automatic: bool = False) -> ResumeDraft:
        profile, revision = self.workspace.profile()
        if revision != request.expected_revision:
            raise RevisionConflict("The source profile changed. Review the saved profile before creating a draft.")
        target = self._target(request.target)
        key = draft_input_key(request, target, model_id)
        if request.reuse:
            with self.workspace.connection() as db:
                row = db.execute("SELECT payload FROM resume_drafts WHERE input_key=? ORDER BY updated_at DESC LIMIT 1", (key,)).fetchone()
            if row:
                return ResumeDraft.model_validate_json(row["payload"])
        draft = analyze_draft(profile, request, target, self.workspace.preferences(), model_id)
        draft = draft.model_copy(update={"automatic": automatic})
        with self.workspace.connection() as db, db:
            db.execute("BEGIN IMMEDIATE")
            if request.reuse:
                row = db.execute("SELECT payload FROM resume_drafts WHERE input_key=? ORDER BY updated_at DESC LIMIT 1", (key,)).fetchone()
                if row:
                    return ResumeDraft.model_validate_json(row["payload"])
            db.execute("INSERT INTO resume_drafts VALUES (?,?,?,?,?,?,?)",
                       (draft.id, draft.target.job_id, revision, key, draft.revision, draft.model_dump_json(), draft.updated_at.isoformat()))
        return draft

    def update(self, identifier: str, edits: DraftEdits) -> ResumeDraft:
        with self.workspace.connection() as db, db:
            db.execute("BEGIN IMMEDIATE")
            draft = self._read(db, identifier)
            if draft.revision != edits.expected_revision:
                raise RevisionConflict("The resume draft changed. Reopen the current draft before editing.")
            updated = apply_edits(draft, edits)
            if updated.revision != draft.revision:
                self._write(db, updated, draft.revision)
        return updated

    def finish_build(self, draft: ResumeDraft, expected_revision: int) -> ResumeDraft:
        with self.workspace.connection() as db, db:
            self._write(db, draft, expected_revision)
        return draft

    def auto_attempt(self, identifier: str, expected_revision: int) -> ResumeDraft:
        with self.workspace.connection() as db, db:
            db.execute("BEGIN IMMEDIATE")
            draft = self._read(db, identifier)
            if draft.revision != expected_revision or not draft.automatic:
                raise RevisionConflict("The resume draft changed during automatic preparation.")
            draft = draft.model_copy(update={"automatic_attempts": draft.automatic_attempts + 1})
            self._write(db, draft, expected_revision)
        return draft

    def preview_result(self, identifier: str, revision: int, result: PreviewResult) -> ResumeDraft:
        with self.workspace.connection() as db, db:
            db.execute("BEGIN IMMEDIATE")
            draft = self._read(db, identifier)
            if draft.revision != revision:
                raise RevisionConflict("The draft changed while its preview was being rendered.")
            draft = draft.model_copy(update={"preview": result})
            self._write(db, draft, revision)
        return draft

    def preview_folder(self, identifier: str) -> Path:
        return local_directory(self.workspace.root, "draft-previews", _draft_id(identifier))

    def preview_path(self, draft: ResumeDraft) -> Path:
        if not draft.preview or draft.preview.status != "ready" or draft.preview.revision != draft.revision or not draft.preview.sha256:
            raise WorkspaceError("Refresh the checked PDF preview for this version first.")
        path = self.preview_folder(draft.id) / f"Preview-{draft.revision}.pdf"
        if not path.is_file() or path.is_symlink() or file_digest(path) != draft.preview.sha256:
            raise WorkspaceError("The preview is missing or changed. Refresh it before saving.")
        return path

    def save_checked(self, identifier: str, expected_revision: int, reviewed_ids: list[str]) -> dict:
        document_folder = None
        destination = None
        try:
            with self.workspace.connection() as db, db:
                db.execute("BEGIN IMMEDIATE")
                draft = self._read(db, identifier)
                if draft.revision != expected_revision or not draft.built:
                    raise RevisionConflict("The resume changed. Refresh its current preview before saving.")
                fingerprint = document_fingerprint(draft)
                if draft.saved_version_id and draft.saved_fingerprint == fingerprint:
                    try:
                        self.workspace.document_path(draft.saved_version_id)
                        return self.workspace.document(draft.saved_version_id)
                    except WorkspaceError:
                        pass  # A checked preview can recover a missing internal file as a new version.
                path = self.preview_path(draft)
                required = {item["id"] for item in review_items(draft)}
                if set(reviewed_ids) != required:
                    raise WorkspaceError("Review and confirm every included example or edited statement before saving the checked PDF.")
                document_id = new_id()
                documents = local_directory(self.workspace.root, "documents")
                document_folder = documents / document_id
                document_folder.mkdir(mode=0o700)
                destination = document_folder / "Resume.pdf"
                with tempfile.NamedTemporaryFile(prefix=".checked-", dir=document_folder, delete=False) as temporary:
                    staged = Path(temporary.name)
                try:
                    shutil.copyfile(path, staged)
                    if file_digest(staged) != draft.preview.sha256:
                        raise WorkspaceError("The checked preview changed during saving.")
                    staged.replace(destination)
                finally:
                    staged.unlink(missing_ok=True)
                included = [bullet for bullet in draft.bullets if bullet.included and bullet.role_id in draft.included_roles]
                selected_ids = list(dict.fromkeys(evidence for bullet in included for evidence in bullet.evidence_ids))
                selected_skills = list(dict.fromkeys(skill.text for skill in draft.skills if skill.included))
                checks = dict(draft.preview.checks)
                checks.update(draft_id=draft.id, draft_revision=draft.revision, writer=draft.writer,
                              target=draft.target.model_dump(mode="json", exclude={"description"}),
                              reviewed_items=[{key: item[key] for key in ("id", "kind", "origin")} for item in review_items(draft)],
                              selection={"mode": draft.mode, "input_fingerprint": fingerprint, "selected_evidence_ids": selected_ids,
                                         "omitted_evidence_ids": [bullet.id for role in draft.source.roles for bullet in role.bullets if bullet.confirmed and bullet.id not in selected_ids],
                                         "selected_skills": selected_skills, "omitted_skills": [skill for skill in draft.source.skills if skill not in selected_skills],
                                         "statement_count": len(included)})
                version = self.workspace.insert_document(db, document_id, draft.target.job_id, draft.profile_revision, checks)
                saved = draft.model_copy(update={"saved_version_id": document_id, "saved_fingerprint": fingerprint})
                self._write(db, saved, draft.revision)
            return version
        except Exception:
            if destination is not None:
                destination.unlink(missing_ok=True)
            if document_folder is not None and document_folder.is_dir():
                document_folder.rmdir()
            raise
