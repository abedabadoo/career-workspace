"""Source-grounded qualification contracts and deterministic extraction."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
import re
from typing import Literal

from pydantic import Field

from .postings import JobPosting
from .priorities import Passage, capability, literal_pattern, normalize, passages
from .profile import LocalModel
from .requirement_extraction import extract, meaningful_requirement, word_stems


@dataclass(frozen=True)
class Concept:
    label: str
    aliases: tuple[str, ...] = ()
    related: tuple[str, ...] = ()
    kind: str = "skill"
    transferable: bool = False


# A shared vocabulary is a starting point for comparison. Unrecognized
# requirements still retain the employer's wording and are evaluated separately.
CONCEPTS = (
    Concept("Identity and access management", ("IAM", "identity management", "identity security", "access management"), ("access reviews", "SSO", "RBAC", "MFA", "PAM")),
    Concept("Single sign-on", ("SSO",), ("SAML", "OIDC", "OAuth")),
    Concept("Access reviews", ("access review", "access certification", "access certifications", "access recertification"), ("RBAC", "identity and access management", "access governance")),
    Concept("Role-based access control", ("RBAC",), ("access reviews", "IAM")),
    Concept("Privileged access management", ("PAM",), ("IAM", "RBAC")),
    Concept("Multifactor authentication", ("multi-factor authentication", "MFA"), ("SSO", "IAM")),
    Concept("Microsoft Entra ID", ("Entra ID", "Azure Active Directory", "Azure AD", "AAD"), ("Microsoft Azure", "SSO", "IAM")),
    Concept("Active Directory", ("AD DS",), ("LDAP", "Windows Server", "IAM")),
    Concept("Okta", related=("SSO", "SAML", "IAM")),
    Concept("SailPoint", ("IdentityIQ", "IdentityNow"), ("access reviews", "IAM")),
    Concept("CyberArk", related=("PAM", "IAM")),
    Concept("SAML", ("Security Assertion Markup Language",)),
    Concept("OAuth", ("OAuth 2.0", "OAuth2")),
    Concept("OIDC", ("OpenID Connect",)),
    Concept("Security operations", ("SOC operations", "security operations center", "security monitoring"), ("SIEM", "incident response", "security alerts")),
    Concept("Incident response", ("incident management", "incident triage", "security incidents", "incident investigation"), ("security alerts", "runbooks", "SIEM", "threat analysis")),
    Concept("Threat detection", ("threat hunting", "detection engineering", "threat analysis"), ("SIEM", "security logs", "incident response")),
    Concept("SIEM", ("security information and event management",), ("Splunk", "Microsoft Sentinel", "Elastic Security", "QRadar")),
    Concept("EDR", ("endpoint detection and response",), ("CrowdStrike", "Microsoft Defender for Endpoint", "SentinelOne")),
    Concept("NDR", ("network detection and response",), ("network monitoring", "IDS", "IPS", "SIEM")),
    Concept("Splunk", related=("SIEM", "log analysis", "logging")),
    Concept("Microsoft Sentinel", ("Azure Sentinel",), ("SIEM", "Microsoft Azure")),
    Concept("CrowdStrike", ("Falcon EDR",), ("EDR", "endpoint security")),
    Concept("Firewalls", ("firewall", "firewall administration", "firewall configuration"), ("network security", "WAF", "FortiGate", "Palo Alto Networks")),
    Concept("Network security", ("network defense",), ("firewalls", "TCP/IP", "NDR", "VPN")),
    Concept("Networking", ("TCP/IP", "network infrastructure", "networking fundamentals"), ("DNS", "routing", "switching", "VPN")),
    Concept("DNS", ("domain name system",)),
    Concept("VPN", ("virtual private network",)),
    Concept("Fortinet", ("FortiGate", "FortiWeb"), ("firewall", "network security")),
    Concept("Palo Alto firewalls", ("Palo Alto firewall", "PAN-OS"), ("firewall", "network security")),
    Concept("Vulnerability management", ("vulnerability assessment", "vulnerability scanning", "vulnerability remediation"), ("security testing", "OWASP", "penetration testing")),
    Concept("Security compliance", ("GRC", "governance risk and compliance", "security control", "security controls"), ("audit", "NIST", "ISO 27001", "SOC 2", "risk management")),
    Concept("Risk management", ("risk assessment", "risk assessments", "risk reviews", "vendor risk")),
    Concept("FedRAMP", related=("NIST 800-53", "security compliance")),
    Concept("NIST 800-53", ("NIST SP 800-53",), ("FedRAMP", "security compliance")),
    Concept("ISO 27001", ("ISO/IEC 27001",), ("security compliance", "audit evidence")),
    Concept("SOC 2", ("SOC2", "SOC 2 Type II"), ("security compliance", "audit evidence")),
    Concept("AWS", ("Amazon Web Services",), ("Azure", "Google Cloud", "cloud infrastructure")),
    Concept("Microsoft Azure", ("Azure",), ("AWS", "Google Cloud", "cloud infrastructure")),
    Concept("Google Cloud", ("Google Cloud Platform", "GCP"), ("AWS", "Azure", "cloud infrastructure")),
    Concept("Oracle Cloud", ("OCI", "Oracle Cloud Infrastructure"), ("AWS", "Azure", "Google Cloud")),
    Concept("Cloud infrastructure", ("cloud engineering", "cloud platforms", "cloud infrastructure management"), ("AWS", "Azure", "Google Cloud", "IaC", "Terraform")),
    Concept("Infrastructure as code", ("IaC", "infrastructure-as-code"), ("Terraform", "Pulumi", "CloudFormation", "Ansible")),
    Concept("Terraform", related=("IaC", "CloudFormation", "Pulumi")),
    Concept("CloudFormation", related=("Terraform", "IaC")),
    Concept("Ansible", related=("automation", "configuration management")),
    Concept("Kubernetes", ("K8s", "EKS", "AKS", "GKE"), ("Docker", "containers", "cloud infrastructure")),
    Concept("Docker", related=("containers", "Kubernetes")),
    Concept("Virtualization", ("virtualisation", "VMware", "vSphere", "Hyper-V")),
    Concept("Nutanix NC2", ("Nutanix Cloud Clusters", "Nutanix Cloud Clusters (NC2)", "NC2"), ("cloud infrastructure", "virtualization", "AWS", "Azure")),
    Concept("Nutanix AHV", ("Nutanix Acropolis Hypervisor", "Nutanix Acropolis", "AHV"), ("virtualization", "VMware")),
    Concept("Nutanix Prism", ("Prism Central",), ("virtualization", "Nutanix NC2")),
    Concept("Nutanix Cloud Platform", ("Nutanix", "NCP"), ("virtualization", "cloud infrastructure")),
    Concept("CI/CD", ("continuous integration", "continuous delivery", "continuous deployment", "CI/CD pipelines"), ("GitHub Actions", "Jenkins", "GitLab CI", "Azure DevOps")),
    Concept("GitOps", related=("CI/CD", "Argo CD", "Flux")),
    Concept("Git", ("version control", "source control"), ("GitHub", "GitLab", "Bitbucket")),
    Concept("GitHub Actions", related=("CI/CD", "Jenkins", "GitLab CI")),
    Concept("GitLab CI", ("GitLab CI/CD",), ("CI/CD", "GitHub Actions")),
    Concept("Jenkins", related=("CI/CD", "GitHub Actions")),
    Concept("Azure DevOps", ("Azure Pipelines",), ("CI/CD", "GitHub Actions", "Microsoft Azure")),
    Concept("Linux", ("Linux/Unix", "Unix")),
    Concept("Windows Server", ("Microsoft Windows Server",)),
    Concept("Observability", ("monitoring and logging", "monitoring, logging", "log analysis", "telemetry"), ("Datadog", "Splunk", "Prometheus", "Grafana", "logging", "monitoring")),
    Concept("Datadog", related=("observability", "monitoring", "Grafana", "Splunk")),
    Concept("Prometheus", related=("observability", "monitoring", "Grafana")),
    Concept("Grafana", related=("observability", "monitoring", "Prometheus")),
    Concept("Python", related=("scripting", "automation")),
    Concept("Bash", related=("shell scripting", "Linux")),
    Concept("PowerShell", related=("scripting", "Windows Server")),
    Concept("JavaScript", ("TypeScript", "Node.js")),
    Concept("Java", related=("Kotlin",)),
    Concept("Go", ("Golang", "Go language")),
    Concept("C++"), Concept("C#", (".NET",)),
    Concept("REST APIs", ("REST API", "RESTful APIs", "API integration", "API integrations"), ("webhooks", "HTTP", "GraphQL")),
    Concept("SQL", ("relational databases", "SQL queries"), ("PostgreSQL", "MySQL", "SQL Server")),
    Concept("PostgreSQL", ("Postgres",), ("SQL",)),
    Concept("Data engineering", ("data pipeline", "data pipelines", "data ingestion", "ETL", "ELT", "data orchestration"), ("SQL", "Python", "Airflow", "Spark")),
    Concept("Databricks", ("Azure Databricks",), ("Apache Spark", "PySpark", "data engineering")),
    Concept("PySpark", related=("Python", "Apache Spark", "Databricks")),
    Concept("Apache Spark", ("Spark",), ("PySpark", "data engineering")),
    Concept("Microsoft Fabric", ("OneLake",), ("Azure", "Data Factory", "Power BI")),
    Concept("Azure Data Factory", ("Data Factory",), ("data engineering", "Microsoft Azure")),
    Concept("Power BI", ("PowerBI",), ("SQL", "data visualization")),
    Concept("Data modeling", ("data modelling", "dimensional modeling", "dimensional data models"), ("SQL", "data engineering")),
    Concept("Large language models", ("LLMs", "LLM", "generative AI", "GenAI")),
    Concept("Retrieval-augmented generation", ("RAG",), ("LLM", "vector databases")),
    Concept("Prompt engineering", related=("LLM", "generative AI")),
    Concept("ServiceNow", related=("ticketing", "incident management")),
    Concept("Excel", ("Microsoft Excel",), ("spreadsheets",)),
    Concept("Financial reporting", ("financial statements", "financial reporting"), ("accounting", "Excel")),
    Concept("Bookkeeping", ("accounts payable", "accounts receivable"), ("accounting",)),
    Concept("Customer service", ("customer support", "customer-facing support"), ("client communication", "help desk"), transferable=True),
    Concept("Technical documentation", ("documentation", "documenting procedures"), ("reporting", "runbooks", "standard operating procedures"), transferable=True),
    Concept("Troubleshooting", ("root cause analysis", "problem solving", "problem-solving"), ("debugging", "incident investigation"), transferable=True),
    Concept("Communication", ("communication skills", "stakeholder communication"), transferable=True),
    Concept("Collaboration", ("teamwork", "cross-functional collaboration"), transferable=True),
    Concept("Project management", ("project coordination",), transferable=True),
    Concept("CompTIA Security+", ("Security+",), kind="certification"),
    Concept("CompTIA CySA+", ("CySA+",), kind="certification"),
    Concept("CCNA", ("Cisco Certified Network Associate",), kind="certification"),
    Concept("SSCP", ("Systems Security Certified Practitioner",), kind="certification"),
    Concept("CISSP", ("Certified Information Systems Security Professional",), kind="certification"),
    Concept("CISM", kind="certification"), Concept("CISA", kind="certification"),
    Concept("CEH", ("Certified Ethical Hacker",), kind="certification"),
    Concept("CPA", ("Certified Public Accountant",), kind="certification"),
    Concept("PMP", ("Project Management Professional",), kind="certification"),
)
CONCEPT_BY_LABEL = {concept.label: concept for concept in CONCEPTS}


@lru_cache(maxsize=1)
def _concept_pattern():
    aliases = sorted(((alias, concept) for concept in CONCEPTS for alias in (concept.label, *concept.aliases)),
                     key=lambda pair: -len(pair[0]))
    patterns = [r"[\s/‐‑–—-]+".join(map(re.escape, re.split(r"[\s‐‑–—-]+", alias))) for alias, _ in aliases]
    lookup = {_alias_key(alias): concept for alias, concept in reversed(aliases)}
    return re.compile(r"(?<![\w+#])(?:" + "|".join(patterns) + r")(?![\w+#])", re.I), lookup


def _alias_key(value: str) -> str:
    return re.sub(r"[\s/‐‑–—-]+", " ", value.casefold())


@lru_cache(maxsize=4096)
def concept_hits(text: str) -> tuple[tuple[Concept, int, int], ...]:
    pattern, concepts = _concept_pattern()
    hits = []
    for match in pattern.finditer(text):
        concept = concepts[_alias_key(match.group())]
        # Lowercase prose 'go' is not the programming language.
        if concept.label == "Go" and match.group() == "go":
            continue
        hits.append((concept, match.start(), match.end()))
    return tuple(hits)


def terms_for(label: str) -> tuple[str, ...]:
    concept = CONCEPT_BY_LABEL.get(label)
    if concept:
        return (concept.label, *concept.aliases)
    cap = capability(label)
    return (label, *cap.phrases) if cap else (label,)


def neighbors_for(label: str) -> tuple[str, ...]:
    concept = CONCEPT_BY_LABEL.get(label)
    if concept:
        return concept.related
    cap = capability(label)
    return cap.related if cap else ()


class ExperiencePath(LocalModel):
    minimum_years: float = Field(ge=0, le=60)
    degree_level: Literal["associate", "bachelor", "master", "doctorate"] | None = None
    degree_subjects: list[str] = Field(default_factory=list)
    scope: list[str] = Field(default_factory=list)
    scope_any: bool = False


class Requirement(LocalModel):
    id: str
    label: str
    source: str
    kind: Literal["skill", "responsibility", "experience", "degree", "certification"]
    priority: Literal["core", "required", "duties", "preferred"]
    alternatives: list[str] = Field(default_factory=list)
    paths: list[ExperiencePath] = Field(default_factory=list)
    degree_subjects: list[str] = Field(default_factory=list)
    transferable: bool = False
    specialty: bool = False


_NUMBERS = {word: number for number, word in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split())}
_NUMBER = r"(?:\d{1,2}(?:\.\d+)?|" + "|".join(_NUMBERS) + r")"
YEARS = re.compile(rf"(?<![\w.$])(?P<minimum>{_NUMBER})\s*(?:\+|(?:or|and)\s+more|(?:to|[-–—])\s*{_NUMBER})?\s*(?:years?|yrs?)\b", re.I)
_DEGREES = {
    "associate": r"associate(?:['’]s|s)(?:\s+degree)?|associate\s+degree|AAS",
    "bachelor": r"bachelor(?:['’]s|s)(?:\s+degree)?|bachelor\s+(?:degree|of\b)|B\.?S\b|B\.?A\b|undergraduate degree",
    "master": r"master(?:['’]s|s)(?:\s+degree)?|master\s+(?:degree|of\b)|M\.?S\b|M\.?A\b|MBA|graduate degree",
    "doctorate": r"doctorate|doctoral degree|Ph\.?D\b",
}
_DEGREE = re.compile(r"\b(?:" + "|".join(f"(?P<{level}>{pattern})" for level, pattern in _DEGREES.items()) + r")\b", re.I)
_ALT_PATH = re.compile(rf"\b(?:or|alternatively)\s+(?=(?:an?\s+)?(?:{_NUMBER}\s*(?:\+|or more|years?)|(?:{'|'.join(_DEGREES.values())})\b|equivalent\b))", re.I)
_EXPERIENCE = re.compile(r"\b(?:experience|hands[- ]on|worked|working|practice|proficiency|minimum|required|background)\b", re.I)
_NOT_EXPERIENCE = re.compile(r"\b(?:residenc[ey]|citizen|company has|our (?:company|history)|years? (?:ago|old|in business|of age|of education)|benefits?|vacation|age of)\b", re.I)
_PREFERRED = re.compile(r"\b(?:preferred|desirable|a plus|nice[- ]to[- ]have)\b", re.I)
_REQUIRED = re.compile(r"\b(?:must|required|minimum|mandatory)\b", re.I)
_EXAMPLES = re.compile(r"\b(?:such as|e\.g\.|one of|any of|at least one)\b", re.I)
_CONNECTOR = re.compile(r"(?:[\s/,;&()]|\band/or\b|\band\b|\bor\b)+", re.I)
_ALTERNATIVE = re.compile(r"\bor\b|/", re.I)
_GENERIC_TITLE = re.compile(r"^(?:remote|hybrid|on[- ]site|contract|full[- ]time|part[- ]time|junior|senior|associate|entry[- ]level|[ivx]+|[12])$", re.I)
_DEGREE_SUBJECT = re.compile(r"\b(?:degree|bachelor(?:['’]s)?|master(?:['’]s)?|doctorate|science|arts|studies)\s+in\s+(.+)", re.I)
_SUBJECT_END = re.compile(rf"\b(?:and|with|plus)\s+(?:(?:at least|a minimum of)\s+)?{_NUMBER}\s*\+?\s*(?:years?|yrs?)\b|[;.]|\(.*\)", re.I)


def number(value: str) -> float:
    return float(_NUMBERS[value.casefold()]) if value.casefold() in _NUMBERS else float(value)


def degree_level(text: str) -> str | None:
    levels = [match.lastgroup for match in _DEGREE.finditer(text)]
    return max(levels, key=tuple(_DEGREES).index) if levels else None


def _minimum_degree(text: str) -> str | None:
    levels = [match.lastgroup for match in _DEGREE.finditer(text)]
    return min(levels, key=tuple(_DEGREES).index) if levels else None


def _degree_subjects(text: str) -> list[str]:
    match = _DEGREE_SUBJECT.search(text)
    if not match:
        return []
    phrase = _SUBJECT_END.split(match[1], maxsplit=1)[0].strip(" ,.")
    subjects = []
    for part in re.split(r"\s*,\s*|\s+or\s+|\s+and\s+", phrase, flags=re.I):
        part = re.sub(r"^(?:an?|the)\s+", "", part.strip(), flags=re.I)
        if not part or len(part) > 100 or re.search(r"\b(?:related field|related technical field|equivalent|similar discipline|relevant field)\b", part, re.I):
            continue
        subjects.append(part)
    return list(dict.fromkeys(subjects))[:8]


def _concept_groups(text: str) -> list[list[Concept]]:
    hits = concept_hits(text)
    groups = []
    index = 0
    while index < len(hits):
        concept, start, end = hits[index]
        run = [concept]
        connectors = []
        following = index + 1
        while following < len(hits):
            next_concept, next_start, next_end = hits[following]
            between = text[end:next_start]
            if concept.kind != next_concept.kind or not _CONNECTOR.fullmatch(between):
                break
            connectors.append(between)
            run.append(next_concept)
            end = next_end
            following += 1
        examples = bool(_EXAMPLES.search(text[max(0, start - 45):start]))
        if examples:
            groups.append(list(dict.fromkeys(run)))
        else:
            first = 0
            alternate = False

            def append_run(last: int):
                items = list(dict.fromkeys(run[first:last + 1]))
                if alternate:
                    groups.append(items)
                else:
                    groups.extend([item] for item in items)

            for position, connector in enumerate(connectors):
                is_alternative = bool(_ALTERNATIVE.search(connector))
                hard_and = bool(re.search(r"\band\b", connector, re.I)) and not is_alternative
                if hard_and or (alternate and "," in connector and not is_alternative):
                    append_run(position)
                    first, alternate = position + 1, False
                else:
                    alternate = alternate or is_alternative
            append_run(len(run) - 1)
        index = following
    return groups


_GENERIC_DURATION = re.compile(r"^(?:relevant|related|professional|practical|technical|hands[- ]on|industry|IT|technology|engineering|security|cybersecurity|information technology|software development|a related (?:field|discipline))(?:\s+(?:experience|work|field|roles?))?$", re.I)
_DURATION_SCOPE = re.compile(r"^\s*(?:of\s+)?(?:(?:hands[- ]on|professional|practical|relevant|related|direct)\s+)*(?:(?:experience|work)\s+)?(?:in|with|using|supporting|developing|building|operating)\s+(.+)", re.I)


def _unknown_duration_scope(chunk: str, end: int) -> list[str]:
    match = _DURATION_SCOPE.match(chunk[end:])
    if not match:
        return []
    scope = re.split(r"[,;.]|\b(?:or equivalent|preferred|required|including|such as)\b", match[1], maxsplit=1, flags=re.I)[0].strip(" :()")
    if not scope or len(scope) > 100 or _GENERIC_DURATION.fullmatch(scope):
        return []
    return [part.strip() for part in re.split(r"\s+or\s+", scope, flags=re.I) if part.strip()]


def _experience_paths(text: str, *, explicit: bool = False) -> list[ExperiencePath]:
    if _NOT_EXPERIENCE.search(text) or (not explicit and not _EXPERIENCE.search(text)):
        return []
    if not YEARS.search(text):
        return []
    paths = []
    chunks = _ALT_PATH.split(text)
    for chunk in chunks:
        match = YEARS.search(chunk)
        if not match:
            degree = _minimum_degree(chunk)
            if len(chunks) > 1 and degree and re.search(r"\bdegree\b|\b(?:bachelor|master)\s+of\b", chunk, re.I):
                paths.append(ExperiencePath(minimum_years=0, degree_level=degree, degree_subjects=_degree_subjects(chunk)))
            continue
        minimum = number(match["minimum"])
        if minimum > 60:
            continue
        # A named technology after a duration is a specific experience
        # requirement. Generic transferable competencies are not tools.
        scope = []
        for group in _concept_groups(chunk):
            scope.extend(concept.label for concept in group if concept.kind == "skill" and not concept.transferable)
        if not scope:
            scope = _unknown_duration_scope(chunk, match.end())
        paths.append(ExperiencePath(minimum_years=minimum, degree_level=_minimum_degree(chunk), degree_subjects=_degree_subjects(chunk),
                                    scope=list(dict.fromkeys(scope)), scope_any=bool(re.search(r"\bor\b", chunk[match.end():], re.I))))
    return paths


_REMAINDER_FILLER = re.compile(r"^(?:(?:must (?:have|possess)|experience|knowledge|familiarity|proficiency|expertise|ability|skills?|hands[- ]on|working|demonstrated|strong|with|in|of|using|and|or|such as|including|a|an|the)\s+)+", re.I)
_REMAINDER_TAIL = re.compile(r"\s+(?:with|in|of|using|and|or|including|such as)$", re.I)
_REMAINDER_GENERIC = word_stems("experience knowledge proficiency expertise ability skills tools systems infrastructure platform platforms technology technologies environment environments working using related relevant equivalent management support engineering required preferred design build maintain manage develop implement configure operate monitor troubleshoot administer deploy test perform deliver write create")


def _unrecognized_spans(phrase: str) -> list[tuple[str, Concept | None]]:
    """Keep independent source terms alongside recognized catalog concepts."""
    hits = concept_hits(phrase)
    if not hits:
        return [(phrase, None)]
    spans = []
    for index in range(len(hits) + 1):
        left = hits[index - 1] if index else None
        right = hits[index] if index < len(hits) else None
        raw = phrase[left[2] if left else 0:right[1] if right else len(phrase)]
        for part in re.split(r"[,;]|\band\b", raw, flags=re.I):
            original = part.strip(" .:()[]-–—")
            label = _REMAINDER_FILLER.sub("", original).strip(" .:()[]-–—")
            label = _REMAINDER_TAIL.sub("", label).strip()
            words = word_stems(label) - _REMAINDER_GENERIC
            if not label or len(label) > 110 or (len(words) < 2 and not (len(words) == 1 and re.fullmatch(r"[A-Z][A-Za-z0-9+#./-]{2,40}", label))):
                continue
            alternative = None
            if left and re.match(r"^or\b", original, re.I):
                alternative = left[0]
            elif right and re.search(r"\bor$", original, re.I):
                alternative = right[0]
            spans.append((label, alternative))
    return list(dict.fromkeys(spans))


def _priority(row: Passage) -> str | None:
    if _PREFERRED.search(row.text) and not _REQUIRED.search(row.text):
        if row.section == "required" and len(list(YEARS.finditer(row.text))) > 1:
            return "required"
        return "preferred"
    if row.section in {"required", "duties", "preferred"}:
        return "required" if _REQUIRED.search(row.text) and row.section != "preferred" else row.section
    if _REQUIRED.search(row.text) or (YEARS.search(row.text) and _EXPERIENCE.search(row.text)):
        return "required"
    return None


def extract_requirements(job: JobPosting) -> list[Requirement]:
    results: dict[tuple, Requirement] = {}
    order = {"core": 0, "required": 1, "duties": 2, "preferred": 3}

    def add(label: str, source: str, kind: str, priority: str, *, alternatives=(), paths=(), subjects=(),
            transferable=False, specialty=False):
        alternatives = list(dict.fromkeys(alternatives))
        key = (kind, tuple(sorted(normalize(item) for item in alternatives)) or normalize(label))
        previous = results.get(key)
        if previous and order[previous.priority] <= order[priority]:
            return
        identifier = sha256(repr(key).encode()).hexdigest()[:20]
        results[key] = Requirement(id=identifier, label=label, source=source, kind=kind, priority=priority,
                                   alternatives=alternatives, paths=list(paths), transferable=transferable,
                                   specialty=specialty, degree_subjects=list(subjects))

    for concept, _, _ in concept_hits(job.title):
        if concept.kind == "skill" and not concept.transferable:
            # Cloud infrastructure is a general occupation. Named vendor products
            # and specific technical specializations retain the hard specialty check.
            add(concept.label, job.title, "skill", "core", alternatives=[concept.label],
                specialty=concept.label != "Cloud infrastructure")
    for parenthetical in re.findall(r"\(([^()]{2,60})\)", job.title):
        if (_GENERIC_TITLE.fullmatch(parenthetical.strip()) or concept_hits(parenthetical)
                or not literal_pattern(parenthetical).search(job.description)):
            continue
        if len(parenthetical.split()) <= 5 and re.search(r"[A-Za-z]", parenthetical):
            add(parenthetical, job.title, "skill", "core", alternatives=[parenthetical], specialty=True)

    rows: list[Passage] = []
    for row in passages(job.description):
        if rows and row.section == rows[-1].section and re.match(r"^or\s+", row.text, re.I) and YEARS.search(row.text):
            previous = rows.pop()
            rows.append(Passage(previous.text + " " + row.text, previous.section, previous.title))
        else:
            inline = re.split(r",\s*(?=[^,]{1,90}\((?:preferred|required)\)\s*(?:,|$))", row.text, flags=re.I)
            rows.extend(Passage(part, row.section, row.title) for part in inline)

    for row in rows:
        priority = _priority(row)
        if not priority or not meaningful_requirement(row.text):
            continue
        source = row.text
        qualified = re.sub(r"\([^()]*\bpreferred\b[^()]*\)", "", source, flags=re.I) if priority == "required" else source
        paths = _experience_paths(qualified, explicit=priority == "required")
        if paths:
            descriptions = []
            for path in paths:
                if not path.minimum_years and path.degree_level:
                    descriptions.append(f"{path.degree_level.capitalize()} degree")
                    continue
                scope = (' or '.join(path.scope) if path.scope_any else ', '.join(path.scope)) if path.scope else "relevant experience"
                descriptions.append(f"{path.minimum_years:g}+ years of {scope}" + (f" with {path.degree_level} degree" if path.degree_level else ""))
            label = " or ".join(descriptions)
            add(label, source, "experience", priority, paths=paths, specialty=any(path.scope for path in paths))
        elif _minimum_degree(source):
            level = _minimum_degree(source)
            add(f"{level.capitalize()} degree", source, "degree", priority,
                alternatives=[level, "equivalent experience"] if re.search(r"\bequivalent\b", source, re.I) else [level],
                subjects=_degree_subjects(source))

        groups = _concept_groups(qualified)
        for group in groups:
            labels = [concept.label for concept in group]
            add(" or ".join(labels), source, group[0].kind, priority, alternatives=labels,
                transferable=all(concept.transferable for concept in group))

        if not paths and not degree_level(source):
            extracted = extract([Passage(source, "required" if priority == "core" else priority, False)])
            if groups:
                for label, alternative in _unrecognized_spans(qualified):
                    if alternative and alternative.kind == "skill":
                        key = ("skill", (normalize(alternative.label),))
                        existing = results.get(key)
                        if existing and existing.source == source and existing.priority != "core":
                            del results[key]
                            add(f"{alternative.label} or {label}", source, "skill", priority, alternatives=[alternative.label, label])
                            continue
                    add(label, source, "responsibility", priority, alternatives=[label])
            else:
                for item in extracted:
                    add(item.label, source, "responsibility", priority, alternatives=[item.label])
    return sorted(results.values(), key=lambda item: order[item.priority])[:60]
