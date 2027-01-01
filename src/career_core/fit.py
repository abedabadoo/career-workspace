"""Explainable fit based on documented qualifications and distinct ranking."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import re
from typing import Literal

from pydantic import Field

from .fit_context import combined_months, employment_interval, location_compatibility, occupation_conflict, role_relation, preference_checks
from .postings import JobPosting, utc_now
from .priorities import literal_pattern
from .profile import ApplicantProfile, ExperienceRole, LocalModel, SearchPreferences
from .requirement_extraction import word_stems
from .requirements import ExperiencePath, Requirement, YEARS, degree_level, extract_requirements, neighbors_for, number, terms_for


class EvidenceReference(LocalModel):
    id: str
    kind: Literal["bullet", "role", "skill", "certification", "education"]
    text: str
    role_id: str | None = None


class RequirementMatch(LocalModel):
    requirement: Requirement
    status: Literal["supported", "related", "missing", "unknown"]
    coverage: float = Field(ge=0, le=1)
    explanation: str
    evidence: list[EvidenceReference] = Field(default_factory=list)


class FitAssessment(LocalModel):
    score: int | None = Field(default=None, ge=0, le=100)
    band: Literal["strong", "potential", "stretch", "unrated"]
    eligibility: Literal["eligible", "review", "excluded"]
    confidence: Literal["high", "medium", "low"]
    relevant_months: int | None = None
    reasons: list[str] = Field(default_factory=list)
    matches: list[RequirementMatch] = Field(default_factory=list)


def _reference(kind, text, *, identifier=None, role_id=None) -> EvidenceReference:
    return EvidenceReference(id=identifier or sha256(f"{kind}:{text}".encode()).hexdigest()[:20],
                             kind=kind, text=text, role_id=role_id)


@dataclass
class _ProfileContext:
    roles: list[ExperienceRole]
    evidence: list[EvidenceReference]
    relevant: list[ExperienceRole]
    total_months: int | None
    relevant_months: int | None
    affinity: float


def _profile_context(profile: ApplicantProfile, title: str, now: datetime) -> _ProfileContext:
    selected = profile.active_evidence()
    roles = [role for role in profile.roles if selected is None or any(
        bullet.confirmed and bullet.id in selected for bullet in role.bullets)]
    evidence = []
    for role in roles:
        if role.title:
            evidence.append(_reference("role", role.title, identifier=role.id, role_id=role.id))
        for bullet in role.bullets:
            if bullet.confirmed and (selected is None or bullet.id in selected):
                evidence.append(_reference("bullet", bullet.text, identifier=bullet.id, role_id=role.id))
    evidence.extend(_reference("skill", value) for value in profile.skills)
    evidence.extend(_reference("certification", value) for value in profile.certifications)
    evidence.extend(_reference("education", item.degree) for item in profile.education if item.degree)
    relevant = [role for role in roles if role_relation(title, role.title) >= 0.6]
    total = combined_months([interval for role in roles if (interval := employment_interval(role.dates, now)) is not None])
    relevant_months = combined_months([interval for role in relevant if (interval := employment_interval(role.dates, now)) is not None])
    affinity = max((role_relation(title, role.title) for role in roles), default=0.0)
    return _ProfileContext(roles, evidence, relevant, total, relevant_months, affinity)


_EVIDENCE_ALIASES = {
    "Cloud infrastructure": ("cloud engineer", "AWS infrastructure", "Azure infrastructure",
                             "Google Cloud infrastructure", "GCP infrastructure", "Oracle Cloud infrastructure"),
}


def _asserted(text: str, label: str) -> bool:
    # Broad evidence aliases are intentionally separate from posting extraction,
    # so a phrase such as AWS infrastructure still preserves AWS as a named requirement.
    for term in (*terms_for(label), *_EVIDENCE_ALIASES.get(label, ())):
        for match in literal_pattern(term).finditer(text):
            before = text[max(0, match.start() - 65):match.start()]
            if re.search(r"\b(?:no experience (?:with|in)|never (?:used|worked with)|without (?:using|experience (?:with|in))|lack(?:ed|ing)?(?: experience (?:with|in))?|unfamiliar with|not used|shadowed|observed)\b[^;.!?]{0,30}$", before, re.I):
                continue
            if term == "Go" and match.group() == "go":
                continue
            return True
    return False


_GENERIC_STEMS = word_stems("manage maintain develop support deliver implement perform assist conduct provide system technical ability knowledge proficiency experience work tool process solution professional")


def _action_overlap(label: str, text: str) -> float:
    wanted = word_stems(label) - _GENERIC_STEMS
    found = word_stems(text)
    shared = wanted & found
    return len(shared) / max(1, len(wanted)) if len(shared) >= 2 else 0.0


def evidence_relevance(text: str, matches: list[RequirementMatch]) -> float:
    """Rank source wording against the same requirements used for fit."""
    weights = {"core": 6, "required": 5, "duties": 3, "preferred": 1}
    score = 0.0
    for match in matches:
        requirement = match.requirement
        if requirement.kind in {"experience", "degree"}:
            continue
        labels = requirement.alternatives or [requirement.label]
        weight = weights[requirement.priority]
        if any(_asserted(text, label) for label in labels):
            score += weight
        elif requirement.kind == "responsibility" and any(_action_overlap(label, text) >= 0.65 for label in labels):
            score += weight * 0.7
        elif any(_asserted(text, neighbor) for label in labels for neighbor in neighbors_for(label)):
            score += weight * 0.2
    return score


def _evidence_matches(requirement: Requirement, context: _ProfileContext) -> RequirementMatch:
    labels = requirement.alternatives or [requirement.label]
    candidates = [item for item in context.evidence if item.kind in {"bullet", "role", "skill"}]
    if requirement.kind == "certification":
        candidates = [item for item in context.evidence if item.kind == "certification"]
    direct = []
    related = []
    for item in candidates:
        exact = any(_asserted(item.text, label) for label in labels)
        if exact or (requirement.kind == "responsibility" and item.kind == "bullet" and
                     any(_action_overlap(label, item.text) >= 0.8 for label in labels)):
            direct.append(item)
        elif requirement.kind != "certification" and any(
            _asserted(item.text, neighbor) for label in labels for neighbor in neighbors_for(label)
        ):
            related.append(item)
        elif requirement.kind == "responsibility" and item.kind == "bullet" and any(
            _action_overlap(label, item.text) >= 0.5 for label in labels
        ):
            related.append(item)
    if direct:
        direct.sort(key=lambda item: (item.kind != "bullet", item.kind != "role"))
        explanation = "The saved profile contains this requirement or an accepted alternative."
        if requirement.kind == "certification":
            explanation = "A matching credential is listed in the profile. Confirm its current validity if required."
        return RequirementMatch(requirement=requirement, status="supported", coverage=1,
                                explanation=explanation, evidence=direct[:5])
    if related:
        return RequirementMatch(requirement=requirement, status="related", coverage=0.35,
                                explanation="The profile contains transferable experience in this area. Direct evidence of the specified requirement is missing.",
                                evidence=related[:5])
    return RequirementMatch(requirement=requirement, status="missing", coverage=0,
                            explanation="No supporting evidence was found in the saved profile.")


def match_profile_requirement(profile: ApplicantProfile, title: str, requirement: Requirement) -> RequirementMatch:
    """Compare an explicitly selected document priority without changing job fit."""
    return _evidence_matches(requirement, _profile_context(profile, title, utc_now()))


_DEGREE_LEVELS = ("associate", "bachelor", "master", "doctorate")


def _degree_evidence(level: str, context: _ProfileContext) -> list[EvidenceReference]:
    minimum = _DEGREE_LEVELS.index(level)
    return [item for item in context.evidence if item.kind == "education" and
            (actual := degree_level(item.text)) is not None and _DEGREE_LEVELS.index(actual) >= minimum]


def _degree_subject_supported(subjects: list[str], evidence: list[EvidenceReference]) -> bool:
    return not subjects or any(_asserted(item.text, subject) or _action_overlap(subject, item.text) >= 0.8
                               for subject in subjects for item in evidence)


_GENERAL_TENURE = {"Identity and access management", "Security operations", "Incident response", "Threat detection", "Network security",
                   "Networking", "Security compliance", "Risk management", "Cloud infrastructure", "Infrastructure as code", "Data engineering",
                   "CI/CD", "Observability", "Data modeling"}


def _scope_duration(label: str, context: _ProfileContext, now: datetime) -> tuple[int | None, list[EvidenceReference]]:
    evidence = [item for item in context.evidence if item.kind in {"bullet", "role", "skill"} and _asserted(item.text, label)]
    intervals = []
    for role in context.roles:
        titled = _asserted(role.title, label)
        demonstrated = any(item.kind == "bullet" and item.role_id == role.id for item in evidence)
        if (titled or (label in _GENERAL_TENURE and demonstrated and role in context.relevant)) and (interval := employment_interval(role.dates, now)) is not None:
            intervals.append(interval)
    explicit = []
    for item in evidence:
        if item.kind != "bullet":
            continue
        for clause in re.split(r"[;.!?]", item.text):
            if not _asserted(clause, label):
                continue
            for duration in YEARS.finditer(clause):
                if number(duration["minimum"]) > 60:
                    continue
                for term in terms_for(label):
                    for occurrence in literal_pattern(term).finditer(clause):
                        if occurrence.end() <= duration.start():
                            between = clause[occurrence.end():duration.start()]
                            close = len(between) <= 50 and bool(re.search(r"\b(?:for|over|during|experience)\b", between, re.I))
                        else:
                            between = clause[duration.end():occurrence.start()]
                            close = 0 <= len(between) <= 55 and bool(re.search(r"\b(?:with|in|using|of|supporting|working)\b", between, re.I))
                        if close and not re.search(r"\band\b", between, re.I):
                            explicit.append(round(number(duration["minimum"]) * 12))
    dated = combined_months(intervals)
    durations = [*explicit, *([dated] if dated is not None else [])]
    return (max(durations) if durations else None), evidence[:5]


def _path_result(path: ExperiencePath, context: _ProfileContext, now: datetime) -> tuple[float, str, list[EvidenceReference], int | None]:
    education = _degree_evidence(path.degree_level, context) if path.degree_level else []
    if path.degree_level and not education:
        if any(item.kind == "education" for item in context.evidence):
            return 0.0, "missing", [], None
        return 0.2, "unknown", [], None
    if path.degree_subjects and not _degree_subject_supported(path.degree_subjects, education):
        return 0.4, "unknown", education[:5], None
    if path.minimum_years == 0 and education:
        return 1.0, "supported", education[:5], None
    if path.scope:
        values = [_scope_duration(label, context, now) for label in path.scope]
        if path.scope_any:
            months, evidence = max(values, key=lambda pair: pair[0] if pair[0] is not None else -1)
        else:
            months = min(value[0] for value in values) if all(value[0] is not None for value in values) else None
            evidence = [item for _, items in values for item in items]
    else:
        months = context.relevant_months
        evidence = [_reference("role", f"{role.title} ({role.dates})", identifier=role.id, role_id=role.id)
                    for role in context.relevant if employment_interval(role.dates, now) is not None]
    minimum = path.minimum_years * 12
    if months is not None:
        fraction = min(1.0, months / max(1, minimum))
        return fraction, "supported" if months >= minimum else "missing", (education + evidence)[:6], months
    if not path.scope and context.total_months is not None and context.total_months < minimum:
        return 0.0, "missing", education, None
    return (0.35 if evidence else 0.12), "unknown" if evidence or not context.roles else "missing", (education + evidence)[:6], None


def _experience_match(requirement: Requirement, context: _ProfileContext, now: datetime) -> RequirementMatch:
    results = [_path_result(path, context, now) for path in requirement.paths]
    best = max(range(len(results)), key=lambda index: (results[index][1] == "supported", results[index][0]))
    coverage, status, evidence, months = results[best]
    path = requirement.paths[best]
    if status == "supported":
        if months is None:
            explanation = "The saved education supports an accepted degree pathway."
        else:
            explanation = f"The profile supports {months / 12:g} years against the {path.minimum_years:g}-year minimum. Overlapping employment periods count once."
    elif months is not None:
        explanation = f"The applicable minimum is {path.minimum_years:g} years. The saved profile documents {months / 12:.1f} years for this scope."
    elif path.degree_level and not _degree_evidence(path.degree_level, context):
        explanation = f"One qualification path requires a {path.degree_level} degree and {path.minimum_years:g} years. The saved profile does not establish an applicable pathway."
    elif path.degree_subjects and not _degree_subject_supported(path.degree_subjects, _degree_evidence(path.degree_level, context) if path.degree_level else []):
        explanation = "The applicable qualification path specifies a degree subject that the saved education details do not establish."
    elif path.scope:
        explanation = f"The posting asks for {path.minimum_years:g} years in the specified technology or discipline. Its duration could not be established from the profile."
    else:
        explanation = f"The posting asks for {path.minimum_years:g} years of relevant experience. Dated roles do not establish that minimum."
    return RequirementMatch(requirement=requirement, coverage=coverage, status=status, explanation=explanation, evidence=evidence)


def _degree_match(requirement: Requirement, context: _ProfileContext) -> RequirementMatch:
    level = requirement.alternatives[0]
    evidence = _degree_evidence(level, context)
    if evidence and _degree_subject_supported(requirement.degree_subjects, evidence):
        return RequirementMatch(requirement=requirement, status="supported", coverage=1,
                                explanation="The profile lists a degree at the stated education level. Check any subject-specific qualification in the posting.", evidence=evidence)
    if evidence:
        return RequirementMatch(requirement=requirement, status="related", coverage=0.6,
                                explanation="The profile lists the requested degree level. The specified study discipline is not established.", evidence=evidence)
    if "equivalent experience" in requirement.alternatives and context.relevant_months:
        return RequirementMatch(requirement=requirement, status="related", coverage=0.65,
                                explanation="Relevant employment is documented. The employer will need to determine whether it is equivalent to the stated degree.")
    return RequirementMatch(requirement=requirement, status="missing", coverage=0,
                            explanation="The specified degree level is not listed in the profile.")


def _mean(items: list[RequirementMatch], default: float) -> float:
    return sum(item.coverage for item in items) / len(items) if items else default


def assess_fit(profile: ApplicantProfile, job: JobPosting, preferences: SearchPreferences, *, now: datetime | None = None) -> FitAssessment:
    now = now or utc_now()
    context = _profile_context(profile, job.title, now)
    requirements = extract_requirements(job)
    matches = []
    for item in requirements:
        if item.kind == "experience":
            match = _experience_match(item, context, now)
        elif item.kind == "degree":
            match = _degree_match(item, context)
        else:
            match = _evidence_matches(item, context)
        matches.append(match)

    location_status, location_reason = location_compatibility(job, preferences)
    reasons = [location_reason]
    track = next((item for item in profile.tracks if item.id == profile.active_track_id), None)
    target_titles = (track.target_titles if track and track.target_titles else preferences.target_titles) or [role.title for role in context.roles]
    conflict = occupation_conflict(job.title, target_titles)
    if conflict:
        reasons.append("The primary occupation in the job title is outside the selected career field.")
    eligibility = "excluded" if conflict or location_status == "excluded" else location_status
    for status, explanation in preference_checks(job, preferences, requirements):
        reasons.append(explanation)
        if status == "excluded" or (status == "review" and eligibility == "eligible"):
            eligibility = status
    primary = [match for match in matches if match.requirement.priority in {"core", "required"}
               and match.requirement.kind in {"skill", "responsibility"} and not match.requirement.transferable]
    duties = [match for match in matches if match.requirement.priority == "duties" and not match.requirement.transferable]
    preferred = [match for match in matches if match.requirement.priority == "preferred"]
    duration = [match for match in matches if match.requirement.kind in {"experience", "degree"} and match.requirement.priority in {"core", "required"}]
    credentials = [match for match in matches if match.requirement.kind == "certification" and match.requirement.priority in {"core", "required"}]
    transferable = [match for match in matches if match.requirement.transferable and match.requirement.priority != "preferred"]
    substantive = [match for match in matches if match.requirement.priority != "preferred" and not match.requirement.transferable]
    if not context.evidence or not job.description.strip() or not substantive:
        reasons.append("Add a profile with experience evidence and a substantive job description to calculate a fit score.")
        return FitAssessment(band="unrated", eligibility=eligibility, confidence="low", reasons=reasons,
                             relevant_months=context.relevant_months, matches=matches)

    primary_score = _mean(primary, _mean(duties, 0.4))
    secondary_score = _mean(duties + credentials, primary_score)
    senior = bool(re.search(r"\b(?:senior|principal|staff|director|head of|lead|manager)\b", job.title, re.I))
    months = context.relevant_months or 0
    default_experience = (min(1.0, months / 60) if senior else min(1.0, months / 12)) if months else 0.4
    # 45 core/occupation, 25 relevant experience, 15 secondary, 10 transferable, 5 preferred.
    occupation_score = context.affinity
    if occupation_score < 0.65 and primary_score >= 0.8 and context.roles:
        occupation_score = 0.65  # direct requirements can establish an adjacent move
    score = round(15 * occupation_score + 30 * primary_score + 25 * _mean(duration, default_experience)
                  + 15 * secondary_score + 10 * _mean(transferable, primary_score) + 5 * _mean(preferred, 1.0))

    unknown = any(match.status == "unknown" for match in substantive)
    if eligibility == "excluded":
        score = min(score, 25)
    for match in substantive:
        item = match.requirement
        if item.priority not in {"core", "required"} or match.status == "supported":
            continue
        if item.kind == "experience":
            if match.coverage < 0.5:
                score = min(score, 48 if match.status == "missing" else 64)
            else:
                score = min(score, 79 if match.coverage >= 0.85 else 69)
            reasons.append(match.explanation)
        elif item.specialty and item.priority == "core":
            score = min(score, 64 if match.status == "missing" else 69)
            reasons.append(f"The job title specifically names {item.label}. Direct profile evidence is missing.")
        elif item.kind in {"degree", "certification"}:
            score = min(score, 74)
            reasons.append(f"Review the required qualification: {item.label}.")
    if senior and not duration and months < 60:
        score = min(score, 72)
        reasons.append("The job title indicates senior-level responsibility. The profile documents less than five years in related roles.")
    if not primary and not duties:
        score = min(score, 69)
    if eligibility == "eligible" and (unknown or any(match.status != "supported" for match in duration + credentials)):
        eligibility = "review"
    confidence = "low" if len(substantive) < 2 else "medium" if unknown or not context.roles or eligibility == "review" else "high"
    if confidence == "low":
        score = min(score, 74)
    score = max(0, min(score, 100))
    if context.relevant_months is not None:
        reasons.append(f"Related dated roles cover {context.relevant_months / 12:.1f} years, counting overlapping periods once.")
    supported = [match.requirement.label for match in primary if match.status == "supported"]
    if supported:
        reasons.append("Direct profile evidence: " + ", ".join(dict.fromkeys(supported)) + ".")
    band = "strong" if score >= 80 else "potential" if score >= 65 else "stretch"
    return FitAssessment(score=score, band=band, eligibility=eligibility, confidence=confidence,
                         relevant_months=context.relevant_months, reasons=list(dict.fromkeys(reasons)), matches=matches)


def priority_key(job: JobPosting, fit: FitAssessment, *, now: datetime | None = None) -> tuple:
    """Recent qualified roles first. A posting's date cannot change its fit."""
    now = now or utc_now()
    age = max(0, (now - job.posted_at).total_seconds() / 86400) if job.posted_at else float("inf")
    score = fit.score if fit.score is not None else -1
    if fit.eligibility == "excluded":
        tier = 7
    elif job.posted_at is None:
        tier = 6
    elif score >= 80 and age <= 3:
        tier = 0
    elif score >= 65 and age <= 3:
        tier = 1
    elif score >= 80:
        tier = 2
    elif score >= 65:
        tier = 3
    elif age <= 3:
        tier = 4
    else:
        tier = 5
    return tier, age, -score, job.first_seen_at, job.provider_id or job.canonical
