"""Relevant employment duration, job families and location compatibility."""
from __future__ import annotations

import calendar
from datetime import datetime
from functools import lru_cache
import re

from .postings import JobPosting
from .profile import SearchPreferences
from .requirement_extraction import word_stems


_FAMILIES = {
    "civil": r"civil engineer|environmental engineer|structural engineer|geotechnical|land survey|construction engineer|water resources|transportation engineer",
    "healthcare": r"nurs(?:e|ing)|physician|medical assistant|clinical therapist|pharmacist|dental|physical therapist|radiolog|clinical technician",
    "manufacturing": r"mechanical engineer|chemical engineer|manufacturing engineer|industrial engineer|machinist|weld(?:er|ing)|assembly technician|quality inspector",
    "education": r"teacher|classroom|instructor|tutor|school counselor",
    "finance": r"accountant|accounting|bookkeep|financial (?:analyst|advisor|planner)|payroll|tax analyst|auditor(?!.*(?:security|IT))",
    "legal": r"paralegal|attorney|lawyer|legal assistant|legal counsel",
    "identity": r"\bIAM\b|identity|access management|access governance|privileged access",
    "security": r"cyber|security|\bSOC\b|\bGRC\b|threat|penetration test|vulnerability|IT audit|information assurance|security compliance",
    "data": r"data (?:engineer|platform|analyst|scien|architect|warehouse)|databricks|\bETL\b|database (?:admin|engineer)|analytics engineer|machine learning|business intelligence",
    "cloud": r"cloud|devops|devsecops|site reliability|\bSRE\b|platform engineer|infrastructure|kubernetes|systems engineer|system administrator|systems administrator",
    "network": r"network|telecommunications|connectivity engineer",
    "software": r"software|developer|programmer|full[- ]stack|front[- ]end|back[- ]end|application engineer|forward[- ]deployed|QA engineer|automation engineer",
    "it_support": r"help[- ]?desk|technical support|IT support|service desk|desktop support|IT technician",
    "sales": r"sales|account executive|business development|recruiter|marketing",
    "retail": r"cashier|retail|^server$|food server|restaurant server|waiter|waitress|barista|dishwasher|bartender|restaurant|store associate|hospitality|housekeep",
    "administration": r"administrative|office assistant|receptionist|executive assistant|office manager|data entry|operations coordinator|customer service",
    "design": r"graphic design|visual design|UX design|product design|fashion design|interior design",
}
_FAMILY_PATTERNS = [(family, re.compile(pattern, re.I)) for family, pattern in _FAMILIES.items()]
_TECH = {"identity", "security", "data", "cloud", "network", "software", "it_support"}
_NEIGHBORS = {
    "identity": {"security", "it_support"},
    "security": {"identity", "cloud", "network", "it_support", "software"},
    "cloud": {"security", "network", "software", "it_support"},
    "data": {"software", "cloud"},
    "network": {"security", "cloud", "it_support"},
    "software": {"cloud", "data", "security"},
    "it_support": {"identity", "security", "cloud", "network"},
    "retail": {"sales", "administration"}, "sales": {"retail", "administration"},
    "administration": {"retail", "sales", "finance"}, "finance": {"administration"},
}
_TITLE_FILLER = {"engineer", "analyst", "manager", "specialist", "associate", "junior", "senior", "lead", "staff",
                 "principal", "intern", "remote", "contract", "officer", "director", "technician", "consultant", "ii", "iii"}


@lru_cache(maxsize=2048)
def occupation(title: str) -> str | None:
    # DevSecOps is primarily cloud delivery, and physical security roles do
    # not automatically share the cybersecurity occupation.
    if re.search(r"\b(?:devsecops|devops|site reliability)\b", title, re.I):
        return "cloud"
    if re.search(r"\b(?:IT|information(?: systems| security)?|security|cyber) audit(?:or|ing)?\b", title, re.I):
        return "security"
    if re.search(r"\b(?:security guard|physical security|security officer)\b", title, re.I) and not re.search(r"\b(?:information|cyber|IT)\b", title, re.I):
        return "physical_security"
    for family, pattern in _FAMILY_PATTERNS:
        if pattern.search(title):
            return family
    return None


def role_relation(job_title: str, other_title: str) -> float:
    if not other_title:
        return 0.0
    left, right = occupation(job_title), occupation(other_title)
    if left and right:
        if left == right:
            return 1.0
        return 0.65 if right in _NEIGHBORS.get(left, set()) else 0.0
    first = word_stems(job_title) - _TITLE_FILLER
    second = word_stems(other_title) - _TITLE_FILLER
    if job_title.casefold() == other_title.casefold():
        return 1.0
    return min(0.8, 0.9 * len(first & second) / max(1, len(first)))


def occupation_conflict(title: str, reference_titles: list[str]) -> bool:
    target = occupation(title)
    references = {family for value in reference_titles if (family := occupation(value))}
    if not target or not references or target in references:
        return False
    if any(role_relation(title, value) > 0 for value in reference_titles):
        return False
    # Only classify a clear cross-industry conflict. An unrecognized
    # occupation and adjacent career moves remain available for review.
    return (target in _TECH and references.isdisjoint(_TECH)) or (target not in _TECH and references <= _TECH)


_MONTHS = {name.casefold(): index for index in range(1, 13)
           for name in (calendar.month_name[index], calendar.month_abbr[index])}
_MONTHS["sept"] = 9
_DATE = re.compile(r"(?:(?P<month>" + "|".join(_MONTHS) + r")\.?\s+)?(?P<year>(?:19|20)\d{2})(?:[-/](?P<numeric>0?[1-9]|1[0-2])(?!\d))?", re.I)


def employment_interval(text: str, now: datetime) -> tuple[int, int] | None:
    matches = list(_DATE.finditer(text))
    if not matches:
        return None

    def value(match, *, start):
        month = (_MONTHS.get((match["month"] or "").casefold()) or
                 (int(match["numeric"]) if match["numeric"] else (12 if start else 1)))
        return int(match["year"]) * 12 + month - 1 + (0 if start else 1)

    first = value(matches[0], start=True)
    present = bool(re.search(r"\b(?:present|current|now|ongoing)\b", text, re.I))
    current_month = now.year * 12 + now.month - 1
    if present:
        end = current_month
    elif len(matches) >= 2:
        end = min(value(matches[-1], start=False), current_month)
    else:
        return None
    return (first, end) if first <= end else None


def combined_months(intervals: list[tuple[int, int]]) -> int | None:
    if not intervals:
        return None
    total = 0
    current_start, current_end = sorted(intervals)[0]
    for first, last in sorted(intervals)[1:]:
        if first <= current_end:
            current_end = max(current_end, last)
        else:
            total += current_end - current_start
            current_start, current_end = first, last
    return total + current_end - current_start


_COUNTRIES = {
    "US": ("United States", "United States of America", "USA", "U.S.A.", "U.S.", "US"),
    "GB": ("United Kingdom", "Great Britain", "U.K.", "UK", "England", "Scotland", "Wales", "Northern Ireland"),
    "CA": ("Canada",), "AU": ("Australia",), "NZ": ("New Zealand",),
    "DE": ("Germany", "Deutschland"), "FR": ("France",), "IE": ("Ireland",),
    "NL": ("Netherlands",), "ES": ("Spain",), "IT": ("Italy",), "PT": ("Portugal",),
    "CH": ("Switzerland",), "AT": ("Austria",), "BE": ("Belgium",), "SE": ("Sweden",),
    "NO": ("Norway",), "DK": ("Denmark",), "FI": ("Finland",), "PL": ("Poland",),
    "UA": ("Ukraine",), "IN": ("India",), "PK": ("Pakistan",), "JP": ("Japan",),
    "SG": ("Singapore",), "PH": ("Philippines",), "MX": ("Mexico",), "BR": ("Brazil",),
    "AR": ("Argentina",), "CO": ("Colombia",), "ZA": ("South Africa",), "AE": ("United Arab Emirates", "UAE"),
    "IL": ("Israel",), "CN": ("China",), "KR": ("South Korea",), "TW": ("Taiwan",),
}
_EU = {"DE", "FR", "IE", "NL", "ES", "IT", "PT", "AT", "BE", "SE", "DK", "FI", "PL"}
_EUROPE = _EU | {"GB", "CH", "NO", "UA", "CZ", "GR", "HU", "RO", "SK", "SI", "HR", "BG", "EE", "LV", "LT", "LU", "IS", "RS", "TR"}
_APAC = {"AU", "NZ", "IN", "PK", "JP", "SG", "PH", "CN", "KR", "TW", "MY", "ID", "TH", "VN", "BD", "LK", "HK"}
_LATAM = {"MX", "BR", "AR", "CO", "CL", "PE", "UY", "EC", "BO", "CR", "PA", "GT", "DO", "PY", "VE", "SV", "HN", "NI"}
_US_REGIONS = set("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split())


def _country_code(value: str) -> str:
    normalized = value.strip().casefold()
    for code, aliases in _COUNTRIES.items():
        if normalized == code.casefold() or normalized in (alias.casefold() for alias in aliases):
            return code
    return "GB" if normalized == "uk" else value.strip().upper()


def _countries(text: str, *, include_regions: bool = True) -> set[str]:
    found = {code for code, aliases in _COUNTRIES.items() if any(
        re.search(r"(?<![\w])" + re.escape(alias) + r"(?![\w])", text, re.I) for alias in aliases)}
    if re.search(r"\b(?:EU|European Union)\b", text, re.I):
        found.update(_EU)
    if re.search(r"\b(?:Europe|European Economic Area)\b", text, re.I):
        found.update(_EUROPE)
    if re.search(r"\bEMEA\b", text, re.I):
        found.update(_EUROPE | {"AE", "IL", "ZA", "EG", "SA", "KE", "NG", "MA", "QA", "JO"})
    if re.search(r"\b(?:APAC|Asia[- ]Pacific)\b", text, re.I):
        found.update(_APAC)
    if re.search(r"\b(?:LATAM|Latin America)\b", text, re.I):
        found.update(_LATAM)
    if include_regions and any(part.strip().rstrip(".") in _US_REGIONS for part in re.split(r"[,;|–—/·]", text)):
        found.add("US")
    return found


def location_compatibility(job: JobPosting, preferences: SearchPreferences) -> tuple[str, str]:
    location = job.location.strip()
    workplace = job.workplace_type
    if workplace == "unspecified":
        if re.search(r"\bhybrid\b", location, re.I):
            workplace = "hybrid"
        elif re.search(r"\bremote\b|\bwork from home\b", location, re.I):
            workplace = "remote"
    remote = workplace == "remote"
    if remote and not preferences.include_remote:
        return "excluded", "Your search preferences exclude fully remote jobs."

    explicit_location = _countries(location, include_regions=False)
    countries = _countries(location)
    reported = {_country_code(value) for value in job.location_countries if value.strip()}
    if reported and not explicit_location:
        countries = reported
    elif not (remote and explicit_location and len(explicit_location) == 1 and len(reported) == 1 and explicit_location.isdisjoint(reported)):
        countries.update(reported)
    # Only explicit workplace statements in the posting add jurisdiction
    # information. A distributed company or 'remote access' duty is irrelevant.
    restrictions = []
    for line in job.description.splitlines():
        if re.match(r"^\s*(?:[-*•]\s*)?(?:location\s*:|work location\s*:|remote(?: within| in| -|:)|must (?:be located|reside|be based|live) in\b|(?:candidates|applicants) must (?:reside|be based|be located) in\b)", line, re.I):
            restrictions.append(line.strip()[:250])
    explicit = _countries(" ".join(restrictions))
    if explicit:
        countries = explicit
        location = " · ".join(restrictions) if restrictions else location
    country = _country_code(preferences.country)
    if country and countries and country not in countries:
        return "excluded", f"The posting specifies {location or ', '.join(sorted(countries))}, outside your selected work country ({preferences.country})."
    if remote and not countries:
        return "review", "Remote location is listed, but the permitted work country is unspecified."
    if not location and not countries:
        return "review", "The posting does not identify a work location."
    if not remote and preferences.location and not preferences.open_to_relocation:
        city = preferences.location.split(",", 1)[0].strip().casefold()
        if city and city not in location.casefold():
            # City aliases and regional commutes are not reliably inferred.
            return "review", f"Confirm that the work location ({location}) is compatible with your preferred location."
    return "eligible", "The listed location is compatible with your search preferences."
