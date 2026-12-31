"""Analyze, build and edit local resume drafts without modifying source evidence."""
from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import CancelledError
from hashlib import sha256
import json
import re

from career_core.fit import assess_fit, match_profile_requirement
from career_core.postings import JobPosting, utc_now
from career_core.profile import ApplicantProfile, SearchPreferences
from career_core.requirements import Requirement
from resume_engine.editor_layout import LayoutOverflow, as_candidate, plan_layout, template_for
from resume_engine.editor_models import DraftBullet, DraftEdits, DraftPriority, DraftRequest, DraftSkill, ResumeDraft, ResumeTarget
from resume_engine.layout import Typesetter
from resume_engine.profile_adapter import document_profile
from resume_engine.writing import WriterProposals, acceptable_rewrite, example_wording, relevance, rewrite_offline, transferable_summary
from .selection import choose_source_content


def _digest(value) -> str:
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def draft_input_key(request: DraftRequest, target: ResumeTarget, model_id: str = "none") -> str:
    return _digest({"profile_revision": request.expected_revision, "target": target.model_dump(mode="json"),
                    "workflow": request.workflow, "mode": request.mode, "page_size": request.page_size,
                    "page_limit": request.page_limit, "model": model_id if request.mode != "verified" else "none"})


def identify_manual_target(target: ResumeTarget) -> ResumeTarget:
    """Use an explicit posting heading when manual company or title is blank."""
    company, title = target.company, target.title
    for line in [item.strip() for item in target.description.splitlines() if item.strip()][:12]:
        line = line.strip("#* ")
        if not company:
            named = re.fullmatch(r"(?:company(?: name)?|employer)\s*:\s*(.{1,200})", line, re.I)
            if named:
                company = named[1]
        if not title:
            named = re.fullmatch(r"(?:job title|position|role)\s*:\s*(.{1,200})", line, re.I)
            if named:
                title = named[1]
        if company and title:
            break
        if not (company or title) and not re.search(r"[.!?:]$|\b(?:we are|we're|you will|apply now|looking for)\b", line, re.I):
            heading = re.fullmatch(r"(.{2,120}?)\s+(?:at|@)\s+(.{2,120})", line, re.I)
            if heading:
                title, company = heading[1], heading[2]
    return target.model_copy(update={"company": company, "title": title})


def analyze_draft(profile: ApplicantProfile, request: DraftRequest, target: ResumeTarget,
                  preferences: SearchPreferences, model_id: str = "none") -> ResumeDraft:
    # The user may analyze a manual description without creating a posting in
    # the opportunity database. The placeholder URL is never shown or exported.
    posting = JobPosting(url=target.url or "https://example.invalid/manual-posting", company=target.company or "Employer",
                         title=target.title or "General resume", description=target.description, location=target.location)
    assessment = assess_fit(profile, posting, preferences)
    priorities = [DraftPriority(match=item) for item in assessment.matches]
    return ResumeDraft(profile_revision=request.expected_revision, source=profile, target=target,
                       workflow=request.workflow, mode=request.mode, page_size=request.page_size,
                       page_limit=request.page_limit, input_key=draft_input_key(request, target, model_id),
                       priorities=priorities, included_roles=[role.id for role in profile.roles if role.company and role.title])


def _source_evidence(profile: ApplicantProfile) -> dict[str, tuple[str, str]]:
    allowed = profile.active_evidence()
    return {bullet.id: (role.id, bullet.text) for role in profile.roles for bullet in role.bullets
            if bullet.confirmed and (allowed is None or bullet.id in allowed)}


def _bullet_is_source(bullet: DraftBullet, evidence: dict[str, tuple[str, str]]) -> bool:
    return bullet.origin == "source" and any(evidence.get(identifier) == (bullet.role_id, bullet.text) for identifier in bullet.evidence_ids)


def apply_edits(draft: ResumeDraft, edits: DraftEdits) -> ResumeDraft:
    values = draft.model_dump()
    evidence = _source_evidence(draft.source)
    if edits.priorities is not None:
        existing = {priority.match.requirement.id: priority for priority in draft.priorities}
        priorities = []
        for choice in edits.priorities:
            previous = existing.get(choice.id)
            if previous and previous.match.requirement.label == choice.label:
                match = previous.match
            else:
                requirement = Requirement(id=choice.id, label=choice.label, source="Selected by applicant",
                                          priority="required", kind="responsibility", alternatives=[choice.label])
                match = match_profile_requirement(draft.source, draft.target.title, requirement)
            priorities.append(DraftPriority(match=match, enabled=choice.enabled))
        values["priorities"] = priorities
    if edits.bullets is not None:
        existing = {bullet.id: bullet for bullet in draft.bullets}
        bullets = []
        for edit in edits.bullets:
            old = existing.get(edit.id)
            if old and old.text == edit.text and old.role_id == edit.role_id:
                bullets.append(old.model_copy(update={"included": edit.included}))
                continue
            exact = next((identifier for identifier, data in evidence.items() if data == (edit.role_id, edit.text)), None)
            citations = [exact] if exact else old.evidence_ids if old and old.role_id == edit.role_id else []
            bullets.append(DraftBullet(**edit.model_dump(), evidence_ids=citations, origin="source" if exact else "manual"))
        values["bullets"] = bullets
    if edits.skills is not None:
        existing = {skill.id: skill for skill in draft.skills}
        skills = []
        for edit in edits.skills:
            old = existing.get(edit.id)
            if old and old.text == edit.text:
                skills.append(old.model_copy(update={"included": edit.included}))
            else:
                skills.append(DraftSkill(**edit.model_dump(), origin="source" if edit.text in draft.source.skills else "manual"))
        values["skills"] = skills
    if edits.included_roles is not None:
        values["included_roles"] = edits.included_roles
    if edits.summary is not None and edits.summary != draft.summary:
        values.update(summary=edits.summary, summary_origin="manual")
    for field in ("page_size", "page_limit", "mode"):
        value = getattr(edits, field)
        if value is not None:
            values[field] = value
    if edits.mode is not None and edits.mode != draft.mode:
        values["built"] = False
    # Repeated autosave requests containing identical values preserve the
    # current checked preview and revision.
    changed = ResumeDraft.model_validate(values)
    if changed.model_dump() == draft.model_dump():
        return draft
    return changed.model_copy(update={"revision": draft.revision + 1, "updated_at": utc_now(), "preview": None})


def review_items(draft: ResumeDraft) -> list[dict]:
    evidence = _source_evidence(draft.source)
    included_roles = set(draft.included_roles)
    items = []
    for bullet in draft.bullets:
        if bullet.included and bullet.role_id in included_roles and not _bullet_is_source(bullet, evidence):
            items.append({"id": bullet.id, "kind": "statement", "origin": bullet.origin, "text": bullet.text})
    for skill in draft.skills:
        if skill.included and skill.text not in draft.source.skills:
            items.append({"id": skill.id, "kind": "skill", "origin": skill.origin, "text": skill.text})
    if draft.summary and draft.summary_origin == "manual":
        items.append({"id": "summary", "kind": "summary", "origin": "manual", "text": draft.summary})
    return items


def document_fingerprint(draft: ResumeDraft) -> str:
    return _digest({"profile_revision": draft.profile_revision, "source": draft.source.model_dump(mode="json"),
                    "target": draft.target.model_dump(mode="json"), "workflow": draft.workflow, "mode": draft.mode,
                    "page_size": draft.page_size, "page_limit": draft.page_limit, "roles": draft.included_roles,
                    "bullets": [bullet.model_dump(mode="json", exclude={"id"}) for bullet in draft.bullets if bullet.included and bullet.role_id in draft.included_roles],
                    "skills": [skill.model_dump(mode="json", exclude={"id"}) for skill in draft.skills if skill.included], "summary": draft.summary,
                    "summary_origin": draft.summary_origin})


def _check_cancel(cancelled):
    if cancelled():
        raise CancelledError("Resume generation cancelled.")


def build_content(draft: ResumeDraft, *, cancelled=lambda: False, progress=lambda message, fraction: None,
                  writer: Callable | None = None) -> ResumeDraft:
    profile = document_profile(draft.source)
    quick = draft.workflow == "quick_part_time"
    rank = relevance(draft.priorities, quick=quick)
    priority_matches = [item.match for item in draft.priorities if item.enabled and item.match.requirement.kind in {"skill", "responsibility"}]
    evidence = _source_evidence(draft.source)
    notes = []
    progress("Selecting relevant source experience", 0.15)
    _check_cancel(cancelled)
    proposals = WriterProposals()
    writer_name = "offline"
    if writer is not None and draft.mode != "verified" and (draft.mode == "rewrite" or priority_matches):
        try:
            progress("Writing with your local model", 0.30)
            proposals, writer_name = writer(draft, evidence, priority_matches, cancelled)
            proposals = WriterProposals.model_validate(proposals)
            if not proposals.rewrites and not proposals.examples:
                writer_name = "offline"
                notes.append("The selected model did not produce usable suggestions. Offline writing was used.")
        except CancelledError:
            raise
        except Exception:
            # A disconnected or incompatible optional model never prevents
            # construction of an editable source-based draft.
            notes.append("The selected model could not finish this draft. Offline writing was used.")
            writer_name = "offline"
    _check_cancel(cancelled)
    rewrites = {item.evidence_id: item.text for item in proposals.rewrites if item.evidence_id in evidence}
    bullets = []
    for role in profile.roles:
        for source in role.bullets:
            _check_cancel(cancelled)
            text = source.text
            if draft.mode == "rewrite":
                proposed = rewrites.get(source.id)
                text = proposed if proposed and acceptable_rewrite(source.text, proposed) else rewrite_offline(source.text, rank, quick=quick)
            bullets.append(DraftBullet(role_id=role.id, text=text, evidence_ids=[source.id],
                                       origin="source" if text == source.text else "rewrite"))

    skills = [DraftSkill(text=skill, origin="source") for skill in profile.skills]
    if draft.mode == "inspiration" and not quick:
        progress("Preparing alternative achievement examples", 0.5)
        generated = {item.priority_id: item.text for item in proposals.examples}
        used = set()
        # Keep direct source accomplishments available alongside the original
        # examples and never manufacture an employer or employment period.
        for match in priority_matches[:6]:
            label = match.requirement.label
            if not label:
                continue
            wording = generated.get(match.requirement.id) or example_wording(match, used)
            if wording in used:
                continue
            used.add(wording)
            direct_rank = relevance([DraftPriority(match=match)])
            role = max(profile.roles, key=lambda item: max((direct_rank(bullet.text) for bullet in item.bullets), default=0), default=None)
            bullets.append(DraftBullet(role_id=role.id if role else None, text=wording, origin="example"))
            if match.requirement.kind == "skill" and match.status != "supported":
                skill = (match.requirement.alternatives or [label])[0]
                if len(skill) <= 75 and not any(existing.text.casefold() == skill.casefold() for existing in skills):
                    skills.append(DraftSkill(text=skill, origin="example"))
        if used:
            notes.append("Achievement examples are hypothetical. Review included examples and confirm their accuracy before saving a checked PDF.")

    summary = transferable_summary([bullet.text for role in profile.roles for bullet in role.bullets] + profile.skills,
                                   draft.source.availability) if quick else ""
    progress("Fitting the draft to the existing PDF layout", 0.72)
    _check_cancel(cancelled)
    eligible_roles = {role.id for role in profile.roles if role.id in draft.included_roles}
    adapted = profile.model_copy(update={"roles": [role for role in profile.roles if role.id in eligible_roles],
                                        "skills": [skill.text for skill in skills]})
    try:
        selection, selected_skills = choose_source_content(adapted, [as_candidate(bullet) for bullet in bullets if bullet.role_id in eligible_roles],
                                                           [], Typesetter(template_for(draft.page_size)), ranker=rank, summary=summary)
        selected = {candidate.id for candidate in selection.selected}
    except ValueError:
        # The full editor can still open an overlong source. The preview will
        # explain why it cannot be checked until the user removes/edits content.
        selected = {bullet.id for bullet in bullets if bullet.role_id in eligible_roles}
        selected_skills = [skill.text for skill in skills]
    built = draft.model_copy(update={"revision": draft.revision + 1, "updated_at": utc_now(),
                           "bullets": [bullet.model_copy(update={"included": bullet.id in selected}) for bullet in bullets],
                           "skills": [skill.model_copy(update={"included": skill.text in selected_skills}) for skill in skills],
                           "summary": summary, "summary_origin": "source", "built": True, "writer": writer_name,
                           "notes": notes, "preview": None})
    if draft.page_limit == 2:
        # Fill an explicitly extended resume with remaining relevant source
        # statements until the same two-page geometry reaches its capacity.
        rest = sorted((bullet for bullet in built.bullets if not bullet.included and bullet.role_id in eligible_roles),
                      key=lambda bullet: -rank(bullet.text))
        for extra in rest[:60]:
            _check_cancel(cancelled)
            trial = built.model_copy(update={"bullets": [bullet.model_copy(update={"included": True}) if bullet.id == extra.id else bullet for bullet in built.bullets]})
            try:
                plan_layout(trial)
                built = trial
            except (LayoutOverflow, ValueError):
                continue
    _check_cancel(cancelled)
    return ResumeDraft.model_validate(built.model_dump())
