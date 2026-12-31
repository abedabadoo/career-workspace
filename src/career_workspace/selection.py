"""Fit-ranked selection of confirmed source wording within the fixed PDF."""
from __future__ import annotations

from collections.abc import Callable
from career_core.fit import RequirementMatch, evidence_relevance
from resume_engine.layout import Selection, Typesetter
from resume_engine.models import Candidate, Profile


def _height(blocks) -> float:
    return sum(block.height for block in blocks)


def choose_source_content(source: Profile, candidates: list[Candidate], matches: list[RequirementMatch],
                          typesetter: Typesetter, *, ranker: Callable[[str], float] | None = None,
                          summary: str = "") -> tuple[Selection, list[str]]:
    # The renderer measures every line in the existing template. Fixed header,
    # education, certification and interests content is reserved up front.
    fixed = _height(typesetter.blocks(source, [], [], summary))
    available = typesetter.available - fixed
    if available < 0:
        raise ValueError("The fixed profile sections exceed the current one-page template.")

    rank = ranker or (lambda text: evidence_relevance(text, matches))
    ranks = {candidate.id: rank(candidate.text) for candidate in candidates}
    ordered = sorted(candidates, key=lambda candidate: -ranks[candidate.id])
    ordered_skills = sorted(source.skills, key=lambda skill: -rank(skill))
    costs = {}
    for candidate in ordered:
        try:
            costs[candidate.id] = _height(typesetter.bullet_blocks(candidate)) + typesetter.t.bullet_gap
        except ValueError:
            # A long source token may be outside the template's usable width.
            # The original statement remains in the editable source profile.
            continue

    selected: list[Candidate] = []
    selected_ids: set[str] = set()
    skills: list[str] = []
    skills_cost = 0.0
    remaining = available

    def add(candidate: Candidate) -> bool:
        nonlocal remaining
        cost = costs.get(candidate.id)
        if candidate.id in selected_ids or cost is None or cost > remaining + 0.01:
            return False
        selected.append(candidate)
        selected_ids.add(candidate.id)
        remaining -= cost
        return True

    def add_skill(skill: str, limit: float) -> bool:
        nonlocal remaining, skills_cost
        try:
            new_cost = _height(typesetter.blocks(source, [], [*skills, skill], summary)) - fixed
        except ValueError:
            return False
        increase = new_cost - skills_cost
        if new_cost > limit + 0.01 or increase > remaining + 0.01:
            return False
        skills.append(skill)
        skills_cost = new_cost
        remaining -= increase
        return True

    # Give the most relevant skills room, while leaving most page space for
    # accomplishments. Short profiles can use all remaining space afterwards.
    initial_skill_budget = min(available, max(45, min(available * 0.24, 92))) if ordered else available
    for skill in ordered_skills:
        if not ordered or rank(skill) > 0:
            add_skill(skill, initial_skill_budget)

    # Preserve at least one confirmed accomplishment per job where it fits.
    by_role = {role.id: [candidate for candidate in ordered if candidate.role_id == role.id] for role in source.roles}
    roles = sorted(source.roles, key=lambda role: -max((ranks[item.id] for item in by_role[role.id]), default=0))
    for role in roles:
        for candidate in by_role[role.id]:
            if add(candidate):
                break

    for candidate in ordered:
        add(candidate)
    # Use spare lines for additional confirmed profile skills. Keep the same
    # content order as the requirement-ranked list for a consistent preview.
    for skill in ordered_skills:
        if skill not in skills:
            add_skill(skill, available)
    selected.sort(key=lambda candidate: -ranks[candidate.id])
    skills.sort(key=ordered_skills.index)
    blocks = typesetter.blocks(source, selected, skills, summary)
    used = _height(blocks)
    return Selection(selected, blocks, used, typesetter.available - used, used <= typesetter.available + 0.01, []), skills
