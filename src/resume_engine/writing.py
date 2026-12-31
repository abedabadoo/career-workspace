"""Offline writing choices and bounded local-writer proposals."""
from __future__ import annotations

from collections import Counter
import re

from pydantic import Field

from career_core.fit import RequirementMatch, evidence_relevance
from career_core.profile import LocalModel
from career_core.requirement_extraction import qualified_subject, word_stems
from career_core.requirements import concept_hits
from .editor_models import DraftPriority


# Task families express transferable evidence without changing the employer or
# assigning an applicant a task that appears only in a future job's posting.
_TRANSFER = (
    ("customer communication", r"customer|guest|client|member|communication|hospitality|inquiries|complaint", r"(?:communicat|assist|support|resolv|respond|coordinat)\w*.*(?:customer|client|stakeholder|team|request|issue)|customer service"),
    ("organizing and maintaining records", r"document|record|inventory|administrat|data entry|detail|organiza|filing", r"document|record|inventory|reconcil|audit|report|checklist|organiz"),
    ("troubleshooting and resolving issues", r"troubleshoot|repair|maintenance|equipment|issue|problem|operat", r"troubleshoot|resolv|diagnos|repair|investigat|maintain|incident|triage"),
    ("following procedures and completing checks", r"procedur|safety|sanitation|clean|quality|checklist|closing|compliance", r"procedur|checklist|audit|validat|compliance|inspect|verif|quality|document"),
    ("coordinating work and supporting teams", r"team|coordina|collaborat|dependab|reliab|prioriti|schedul|operation", r"coordinat|collaborat|schedul|team|handoff|train|prioriti|support|workflow"),
    ("managing inventory and supplies", r"inventory|stock|supplies|merchandise|warehouse", r"inventory|stock|supplies|merchandise|warehouse|equipment tracking"),
)


def relevance(priorities: list[DraftPriority], *, quick: bool = False):
    active = [item.match for item in priorities if item.enabled]
    weights = [1.0 + 3.0 * (len(active) - index) / max(1, len(active)) for index in range(len(active))]

    def rank(text: str) -> float:
        score = 0.0
        for match, weight in zip(active, weights):
            score += weight * evidence_relevance(text, [match])
            if quick and match.requirement.kind in {"skill", "responsibility"}:
                requirement = match.requirement.label + " " + match.requirement.source
                score += weight * sum(1.3 for _, target, source in _TRANSFER
                                      if re.search(target, requirement, re.I) and re.search(source, text, re.I))
        return score
    return rank


def transferable_summary(texts: list[str], availability: str) -> str:
    evidence = "\n".join(text for text in texts if not qualified_subject(text))
    labels = [label for label, _, pattern in _TRANSFER if re.search(pattern, evidence, re.I)][:3]
    summary = ""
    if labels:
        summary = "Experience in " + (", ".join(labels[:-1]) + " and " + labels[-1] if len(labels) > 1 else labels[0]) + "."
    if availability:
        summary = (summary + " Availability: " + availability).strip()
    return summary


_ACTION = re.compile(r"^(?:managed|maintained|supported|documented|analy[sz]ed|created|developed|designed|built|implemented|automated|configured|reviewed|investigated|coordinated|organized|processed|provided|resolved|answered|prepared|tracked|monitored|tested|completed|performed|conducted|assisted|helped|trained|operated|reconciled|validated|verified)\b", re.I)
_SCOPE = re.compile(r"\b(?:who|whose|which|that|while|when|because|unless|except|only|if|without|not|never)\b", re.I)
_NUMBER = re.compile(r"(?<!\w)(?:\d[\d,]*(?:\.\d+)?(?:\s*%|\s*\+)?|zero|one|two|three|four|five|six|seven|eight|nine|ten|dozen|hundred|thousand)(?!\w)", re.I)
_SWAPS = (
    (r"^I\s+", ""), (r"^Successfully\s+", ""), (r"^Utilized\b", "Used"),
    (r"^Performed\b", "Conducted"), (r"^Conducted\b", "Performed"),
    (r"^Maintained accurate records of\b", "Kept accurate records of"),
    (r"^Provided assistance with\b", "Supported"), (r"^Assisted with\b", "Supported"),
    (r"^Created and maintained\b", "Created and kept up to date"),
    (r"^Documented\b", "Recorded"), (r"^Recorded\b", "Documented"),
    (r"^Identified and resolved\b", "Identified and addressed"),
)


def _numbers(text: str) -> Counter:
    return Counter(re.sub(r"[ ,]", "", match.group().casefold()) for match in _NUMBER.finditer(text))


def source_alternatives(text: str) -> list[str]:
    """Conservative phrasing and independent source clauses; preserve scope."""
    text = text.strip()
    variants = [text]
    # Scope-limited or third-party work stays intact in the offline writer.
    if qualified_subject(text) or _SCOPE.search(text):
        return variants
    for pattern, replacement in _SWAPS:
        changed = re.sub(pattern, replacement, text, count=1, flags=re.I).strip()
        if changed and changed != text:
            variants.append(changed[0].upper() + changed[1:])
    if not _numbers(text):
        # Existing complete independent actions are an honest concise option.
        for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z])|;\s*", text):
            candidate = sentence.strip(" ,;.")
            if _ACTION.match(candidate) and len(candidate.split()) >= 5:
                variants.append(candidate[0].upper() + candidate[1:] + ".")
    return list(dict.fromkeys(variants))


def rewrite_offline(text: str, rank, *, quick: bool = False) -> str:
    variants = source_alternatives(text)
    if len(variants) == 1:
        return text
    floor = rank(text)
    alternatives = [item for item in variants[1:] if rank(item) >= floor - 0.05]
    if not alternatives:
        return text
    return max(alternatives, key=lambda item: (rank(item), -len(item) if quick else len(item)))


def acceptable_rewrite(source: str, draft: str) -> bool:
    if not draft.strip() or len(draft) > 560 or re.search(r"\*\*|\x60|^[-#]\s", draft):
        return False
    if draft == source:
        return True
    if qualified_subject(source) or _SCOPE.search(source) or qualified_subject(draft) or _SCOPE.search(draft):
        return False
    if _numbers(source) != _numbers(draft):
        return False
    ownership = re.compile(r"\b(?:led|owned|directed|supervised|managed a team|headed|solely|independently)\b", re.I)
    leadership = re.compile(r"\b(?:assisted|supported|helped|contributed|participated|under supervision)\b", re.I)
    if ownership.search(draft) and not ownership.search(source):
        return False
    if leadership.search(source) and not leadership.search(draft):
        return False
    source_tools = {concept.label for concept, *_ in concept_hits(source)}
    draft_tools = {concept.label for concept, *_ in concept_hits(draft)}
    if draft_tools - source_tools:
        return False
    original, candidate = word_stems(source), word_stems(draft)
    shared = len(original & candidate)
    return shared >= max(2, int(len(original) * 0.55)) and shared >= max(2, int(len(candidate) * 0.60))


# Offline example pairs cover common job tasks. All are explicitly hypothetical,
# and every example stays separate from the applicant's confirmed source.
_EXAMPLES = (
    (r"\bIAM\b|identity|access review|privileged access", "Reviewed access permissions for a pilot group of 60 accounts, documented exceptions and coordinated remediation with application owners."),
    (r"\bSIEM\b|incident response|security monitoring|threat detection", "Correlated security alerts with event logs, documented triage decisions, and reduced average investigation handoff time from 30 to 18 minutes."),
    (r"\bAWS\b|\bAzure\b|cloud infrastructure|Google Cloud|Terraform|infrastructure as code", "Automated the provisioning of 12 test environments using version-controlled infrastructure configurations, validating resource access and rollback steps before release."),
    (r"\bCI/CD\b|GitOps|continuous integration", "Added deployment validation to CI/CD workflows for four services, detecting nine regressions before production deployment."),
    (r"Kubernetes|Docker|containers", "Containerized a set of internal services, documented deployment and rollback procedures, and validated health checks across staging environments."),
    (r"\bPython\b|scripting|REST API|integration", "Built a Python integration to reconcile deployment records with support tickets through REST APIs, reducing repetitive review work by six hours per week."),
    (r"observability|monitoring|logging|alert", "Connected service health checks with operational alerts and runbooks, reducing median time to investigate recurring incidents by 30%."),
    (r"compliance|audit|risk management|controls", "Standardized evidence collection and control-owner tracking for 24 reviews, reducing the time to assign remediation work from five days to two."),
    (r"\bSQL\b|data analysis|database|reporting|data quality", "Reconciled 18,000 reporting records with SQL and added validation queries to flag recurring data discrepancies before reports were published."),
    (r"customer service|customer support|guest|client communication", "Revised intake guidance for common customer requests and reduced repeat contacts by 19% during a six-week pilot."),
    (r"inventory|warehouse|stock|shipment|order picking", "Reconciled inventory and shipment records, documented discrepancies, and reduced unresolved weekly exceptions from 26 to nine."),
    (r"scheduling|coordination|project management|teamwork", "Coordinated work across four teams, assigned owners to outstanding handoffs, and maintained a shared checklist through the final review."),
    (r"cleaning|sanitation|room reset", "Established a checklist for room resets and supply replenishment, completing each recorded inspection before the next scheduled use."),
    (r"equipment|maintenance|troubleshoot|repair", "Introduced recurring equipment health checks and documented repair steps, reducing repeat service requests during the pilot period."),
    (r"documentation|administration|recordkeeping", "Organized department records, standardized the filing checklist, and resolved recurring gaps during a monthly record review."),
)


def example_wording(match: RequirementMatch, used: set[str]) -> str:
    label = match.requirement.label.strip(" .:;")
    if not label:
        return "Documented the steps of a pilot workflow and coordinated follow-up on recurring exceptions."
    for expression, text in _EXAMPLES:
        if re.search(expression, label, re.I) and text not in used:
            # Use the matched example only if the job's actual named tool is
            # represented; otherwise write a targeted hypothetical scenario.
            tools = concept_hits(label)
            if not tools or any(concept.label in {found.label for found, *_ in concept_hits(text)} for concept, *_ in tools):
                return text
    if match.requirement.kind == "skill" and len(label) <= 75:
        tool = (match.requirement.alternatives or [label])[0]
        return f"Applied {tool} in a pilot workflow, documented the implementation and validation steps, and tracked recurring issues for follow-up."
    if re.match(r"^(?:design|build|maintain|manage|develop|implement|configure|monitor|perform|assist|support|coordinate|handle|review|investigate|document)\b", label, re.I):
        return f"Implemented a repeatable workflow to {label[0].lower() + label[1:]}, documented validation steps, and tracked recurring exceptions."
    return f"Developed a repeatable process for {label[0].lower() + label[1:]}, tracked completion and exceptions, and documented follow-up actions for the team."


class RewriteProposal(LocalModel):
    evidence_id: str = Field(max_length=80)
    text: str = Field(min_length=1, max_length=560)


class ExampleProposal(LocalModel):
    priority_id: str = Field(max_length=80)
    text: str = Field(min_length=1, max_length=560)


class WriterProposals(LocalModel):
    rewrites: list[RewriteProposal] = Field(default_factory=list, max_length=18)
    examples: list[ExampleProposal] = Field(default_factory=list, max_length=8)
