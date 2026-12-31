"""Lay out edited drafts using the existing fixed-geometry typesetter.

Letter is the original template. A4 changes only page dimensions. Allowing a
second page uses the same renderer and repeats the contact header on page two.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re
import tempfile
import unicodedata

import pdfplumber
from pypdf import PdfWriter

from .editor_models import ResumeDraft
from .layout import Selection, Typesetter, clean
from .models import Candidate, Profile, Template
from .profile_adapter import document_profile


class LayoutOverflow(ValueError):
    pass


@dataclass
class DraftLayout:
    typesetter: Typesetter
    pages: list[Selection]
    profile: Profile
    candidates: list[Candidate]
    skills: list[str]
    summary: str


def template_for(page_size: str) -> Template:
    if page_size == "a4":
        return Template(id="public-a4-v1", page_width=595.2756, page_height=841.8898)
    return Template()


def as_candidate(bullet) -> Candidate:
    return Candidate(id=bullet.id, role_id=bullet.role_id or "", slot_id=bullet.evidence_ids[0] if bullet.evidence_ids else bullet.id,
                     text=bullet.text, evidence_ids=bullet.evidence_ids,
                     origin="source" if bullet.origin == "source" else "offline-example" if bullet.origin == "example" else "edited-example")


def _selection(typesetter: Typesetter, profile: Profile, candidates: list[Candidate],
               skills: list[str], summary: str = "") -> Selection:
    blocks = typesetter.blocks(profile, candidates, skills, summary)
    used = sum(block.height for block in blocks)
    return Selection(candidates, blocks, used, typesetter.available - used, used <= typesetter.available + 0.01, [])


def _two_pages(typesetter: Typesetter, source: Profile, candidates: list[Candidate], skills: list[str],
               summary: str) -> list[Selection]:
    by_role = {role.id: [candidate for candidate in candidates if candidate.role_id == role.id] for role in source.roles}
    # Try role boundaries first, then splits within a long employment entry.
    # The continuation repeats the unchanged employer/date/title header.
    splits = []
    for index, role in enumerate(source.roles):
        count = len(by_role[role.id])
        splits.append((index, count, True))
        splits.extend((index, number, False) for number in range(1, count))
    best = None
    for index, count, boundary in splits:
        role = source.roles[index]
        first_roles = source.roles[:index + 1]
        second_roles = source.roles[index + 1:] if boundary else source.roles[index:]
        first_ids = {candidate.id for prior in source.roles[:index] for candidate in by_role[prior.id]}
        first_ids.update(candidate.id for candidate in by_role[role.id][:count])
        first_candidates = [candidate for candidate in candidates if candidate.id in first_ids]
        second_candidates = [candidate for candidate in candidates if candidate.id not in first_ids]
        first_profile = source.model_copy(update={"roles": first_roles, "education": [], "certifications": "", "interests": ""})
        second_profile = source.model_copy(update={"roles": second_roles})
        first = _selection(typesetter, first_profile, first_candidates, [], summary)
        if not first.feasible:
            continue
        second = _selection(typesetter, second_profile, second_candidates, skills)
        if not second.feasible:
            continue
        # Prefer a full first page and avoid splitting a role for a tiny gain.
        score = first.used_height + (28 if boundary else 0)
        if best is None or score > best[0]:
            best = (score, [first, second])
    if best is not None:
        return best[1]
    raise LayoutOverflow("The selected content exceeds two pages. Remove or shorten some statements or skills, or exclude an experience entry.")


def plan_layout(draft: ResumeDraft) -> DraftLayout:
    source = document_profile(draft.source)
    roles = [role for role in source.roles if role.id in draft.included_roles]
    source = source.model_copy(update={"roles": roles})
    role_ids = {role.id for role in roles}
    candidates = [as_candidate(bullet) for bullet in draft.bullets if bullet.included and bullet.role_id in role_ids]
    if any(bullet.included and bullet.role_id is None for bullet in draft.bullets):
        raise ValueError("Choose an experience entry for each included statement.")
    skills = list(dict.fromkeys(skill.text for skill in draft.skills if skill.included))
    typesetter = Typesetter(template_for(draft.page_size))
    full = _selection(typesetter, source, candidates, skills, draft.summary)
    if full.feasible:
        pages = [full]
    elif draft.page_limit == 2:
        pages = _two_pages(typesetter, source, candidates, skills, draft.summary)
    else:
        lines = max(1, round((full.used_height - typesetter.available) / typesetter.t.leading))
        raise LayoutOverflow(f"The current draft exceeds one page by about {lines} lines. Shorten or exclude content, or allow a second page.")
    return DraftLayout(typesetter, pages, source, candidates, skills, draft.summary)


def _normal(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", clean(text)).replace("•", ""))


def render_layout(layout: DraftLayout, destination: Path) -> dict:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if len(layout.pages) == 1:
        details = layout.typesetter.render(layout.pages[0], destination)
        details["page_fill_ratios"] = [details["fill_ratio"]]
    else:
        with tempfile.TemporaryDirectory(prefix=".pages-", dir=destination.parent) as directory:
            writer = PdfWriter()
            reports = []
            for index, page in enumerate(layout.pages):
                path = Path(directory) / f"page-{index + 1}.pdf"
                reports.append(layout.typesetter.render(page, path))
                writer.append(path)
            writer.add_metadata({"/Title": "Resume", "/Author": "Career Workspace"})
            with destination.open("wb") as stream:
                writer.write(stream)
            writer.close()
        details = dict(reports[-1])
        details.update(pages=len(reports), geometry_passed=all(item["geometry_passed"] for item in reports),
                       bounds_passed=all(item["bounds_passed"] for item in reports),
                       full_page_passed=all(item["full_page_passed"] for item in reports),
                       fill_ratio=round(sum(item["fill_ratio"] for item in reports) / len(reports), 4),
                       page_fill_ratios=[item["fill_ratio"] for item in reports],
                       issues=[f"Page {i + 1}: {issue}" for i, report in enumerate(reports) for issue in report["issues"]],
                       pdf_sha256=sha256(destination.read_bytes()).hexdigest())

    # Check all selected content, not only the experience bullet candidates.
    with pdfplumber.open(destination) as pdf:
        extracted = _normal("\n".join(page.extract_text() or "" for page in pdf.pages))
        if len(pdf.pages) != len(layout.pages):
            details["issues"].append("The saved PDF page count changed during rendering.")
        expected = [layout.profile.name, layout.profile.contact, layout.profile.certifications,
                    layout.profile.interests, layout.summary, *layout.skills]
        expected.extend(candidate.text for candidate in layout.candidates)
        for value in expected:
            if value and _normal(value) not in extracted:
                details["issues"].append("A selected statement or profile field did not round-trip to the PDF.")
                break
        template = layout.typesetter.t
        for page, selection in zip(pdf.pages, layout.pages):
            top = template.margin_top
            for block in selection.blocks:
                if block.kind == "pair":
                    split = template.page_width - template.margin_right - block.right_width - 6
                    chars = [char for char in page.chars if top <= (char["top"] + char["bottom"]) / 2 < top + block.height]
                    left = pdfplumber.utils.extract_text([char for char in chars if char["x0"] < split])
                    right = pdfplumber.utils.extract_text([char for char in chars if char["x0"] >= split])
                    if (_normal(block.paragraph.getPlainText()) not in _normal(left or "") or
                        _normal(block.right.getPlainText()) not in _normal(right or "")):
                        details["issues"].append("A displayed employer, date or education field did not round-trip to the PDF.")
                elif block.kind == "text" and block.text and _normal(block.text) not in extracted:
                    details["issues"].append("A displayed profile field did not round-trip to the PDF.")
                top += block.height
    details["issues"] = sorted(set(details["issues"]))
    details["geometry_passed"] = bool(details["geometry_passed"] and not details["issues"])
    details["layout_policy"] = "extended" if len(layout.pages) > 1 else "one-page"
    return details
