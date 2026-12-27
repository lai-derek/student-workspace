"""Extract bounded source language from full ATS content before display truncation.

Full descriptions are transient. Statements remain source language, never an
applicant eligibility conclusion. Dates without an explicit year stay unknown.
"""

from __future__ import annotations

import html
import re
from datetime import date, datetime
from functools import lru_cache
from typing import Any, TypedDict, cast

from bs4 import BeautifulSoup

from . import facts_cache
from .source_constraints import clause_modality, parse_constraints, qualification_heading, source_statements

_FACT_PATTERNS = {
    "class_year_language": (
        r"\b(?:students?|enrolled|pursuing|undergrad\w*|freshm[ae]n|sophomore|"
        r"junior|senior|first.year|second.year)\b"
    ),
    "graduation_window_language": r"\b(?:graduat\w*|class of)\b",
    "work_auth_language": r"work authoriz|sponsorship|authorized to work|citizen|permanent resident|visa",
    "relocation_text": r"\brelocat\w*\b|housing (?:provided|support|allowance)",
    "experience_requirement_text": (
        r"\b\d{1,2}(?:\s*[-–]\s*\d{1,2}|\+)?\s+years?\s+(?:of\s+)?"
        r"(?:(?:(?:professional|relevant|related|industry|work)\s+)?experience\b|(?:in|across)\b)"
    ),
}

_CURRENCY = r"(?:US?\$|\$|€|£|(?:USD|CAD|EUR|GBP)\s*\$?)"
_AMOUNT = r"(?:\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)(?:\s*k\b)?"
_PAY_RANGE = (
    rf"{_CURRENCY}\s*{_AMOUNT}(?:\s*(?:-|–|—|to)\s*(?:{_CURRENCY})?\s*{_AMOUNT})?(?:\s*(?:USD|CAD|EUR|GBP))?"
)
_SUFFIX_UNIT = (
    r"(?:/\s*(?:hr|hour|wk|week|mo|month|yr|year|annum)\b|"
    r"\b(?:per\s+(?:hour|hr|week|wk|month|mo|year|yr|annum)|an\s+hour|a\s+(?:week|month|year)|"
    r"hourly|weekly|bi-?weekly|monthly|annually|annual(?:\s+(?:salary|base|pay|rate|stipend))?)\b)"
)
# "$50/hr - $70/hr": each end of the range has its own unit.
_UNIT_RANGE = rf"{_CURRENCY}\s*{_AMOUNT}\s*{_SUFFIX_UNIT}\s*(?:-|–|—|to)\s*{_PAY_RANGE}\s*{_SUFFIX_UNIT}"
_SUFFIX_PAY_RE = re.compile(rf"({_UNIT_RANGE}|{_PAY_RANGE}\s*{_SUFFIX_UNIT})", re.I)
_PREFIX_UNIT_PAY_RE = re.compile(
    rf"\b(hourly|weekly|bi-?weekly|monthly|annual(?:ly)?)\b"
    rf"(?:\s+(?:pay|rate|wage|salary|base|stipend))?(?:\s*(?:is|of|:|-|–))?\s*({_PAY_RANGE})",
    re.I,
)
_UNIT_NORMALIZED = {
    "hourly": "/hr",
    "weekly": "/week",
    "biweekly": "/biweekly",
    "bi-weekly": "/biweekly",
    "monthly": "/month",
    "annual": "/year",
    "annually": "/year",
}
_NON_WAGE_CONTEXT_RE = re.compile(
    r"\b(?:raised|raising|series\s+[a-z]|seed\s+round|pre-?seed|fundrais\w*|venture\s+capital|"
    r"vc[- ]backed|backed\s+by|valuation|valued\s+at|market\s+cap|arr|revenue|funding|investors?|"
    r"invested|grant|million|billion|"
    r"wellness|health\s+(?:insurance|stipend|benefit)|dental|vision|401\(?k\)?|retirement|"
    r"match(?:ing)?|reimbursement|allowance|tuition|commuter|transit|gym|fitness|meal|food|"
    r"equipment|home\s+office|wfh|learning|education|professional\s+development|relocation|"
    r"housing|travel|sign-?on|signing|bonus|equity|stock|rsu|options|prize|award|"
    r"registration|ticket|fee|per\s+diem)\b|"
    r"\$\s*\d+(?:\.\d+)?\s*[mb]\b",
    re.I,
)
_UNCERTAIN_PAY_RE = re.compile(
    r"~|"
    r"\bapprox\.(?!\w)|"
    r"(?-i:\b(?:est|Est|ca|Ca)\.(?!\w))|"
    r"\b(?:up\s+to|estimated?|approx(?:imately)?|around|targeted|ote|on-?target|"
    r"commission|potential|could\s+(?:be|earn|pay)|may\s+(?:be|earn|pay)|tbd|"
    r"to\s+be\s+determined|doe|competitive|commensurate|varies|unpaid|volunteer)\b",
    re.I,
)
_BENEFITS_PREFIX_RE = re.compile(r"\bbenefits?\b", re.I)
_WORK_HEADING_RE = re.compile(
    r"(?:(?:key|primary|role|your|core)\s+)?responsibilities|"
    r"what\s+you(?:'|’)ll\s+(?:do|be\s+doing|work\s+on)|"
    r"what\s+you\s+will\s+(?:do|be\s+doing|work\s+on)|"
    r"about\s+the\s+(?:role|position|internship|job)|the\s+role|"
    r"(?:role|position|job)\s+(?:overview|summary|description)|"
    r"in\s+this\s+role|day\s+to\s+day|your\s+impact|duties|projects|what\s+the\s+team\s+does|"
    r"(?:(?:in|as\s+part\s+of)\s+this\s+role,?\s+|at\s+[\w&.'’ -]{1,40},?\s+)?you\s*(?:'|’)?(?:ll|\s+will)"
    r"(?:\s+get\s+to)?|responsibilities\s+include|what\s+you\s+will\s+learn|"
    r"the\s+difference\s+you\s+will\s+make|how\s+you\s+will\s+make\s+an\s+impact",
    re.I,
)
_NON_WORK_HEADING_RE = re.compile(
    r"about\s+(?:us|the\s+company|[\w\s]{1,30})|who\s+we\s+are|our\s+(?:mission|story|company)|"
    r"company\s+overview|benefits(?:\s+(?:and|&)\s+(?:perks|compensation))?|perks|"
    r"compensation|salary|equal\s+opportunity(?:\s+employer)?|eeo|accommodations?",
    re.I,
)
_WORK_ACTION_RE = re.compile(
    r"\b(?:you\s+(?:will|['’]ll)|in\s+this\s+role|as\s+an?\s+(?:\w+\s+)?intern|the\s+intern\s+will|"
    r"you\s+are\s+responsible|responsibilities\s+include)\b",
    re.I,
)
_REQUIREMENT = re.compile(
    r"qualifications?|requirements?|must|minimum|eligible|eligibility|enrolled|pursuing|"
    r"graduat|degree|major|field(?:s)? of study|experience|GPA|coursework|citizen|"
    r"sponsorship|authorized to work",
    re.I,
)
_OPTIONAL = re.compile(r"\b(?:preferred|desired|desirable|optional|bonus|nice.to.have|a plus)\b", re.I)


def _optional_statement(statement: str) -> bool:
    # A required heading does not turn an optional bullet into a requirement.
    # Mixed/contradictory mandatory and optional wording still needs checking.
    body = statement.rsplit("\n", 1)[-1]
    inherited = "preferred" if _OPTIONAL.search(statement.split("\n", 1)[0]) else "unspecified"
    return clause_modality(body, inherited) in {"preferred", "not-required"}


def required_statements(text: str) -> str:
    """Keep mandatory/unspecified statements; optional facts are not blockers."""
    return "\n".join(
        statement for statement in _statements(decoded_text(text)) if not _optional_statement(statement)
    )


def academic_major_language(text: str, *, required_only: bool = False) -> str | None:
    """Require an academic-field clause, not a company mention of a discipline.

    Also sanitizes older collector fields during private screening. Preserve
    source wording; neither expand subjects nor infer applicant eligibility.
    """
    matches = []
    for statement in _statements(decoded_text(text)):
        if required_only and _optional_statement(statement):
            continue
        body = statement.rsplit("\n", 1)[-1]
        if re.search(r"our (?:founders?|team|CEO)|\b(?:founder|cofounder)\b", body, re.I) and not re.search(
            r"\b(?:applicants?|candidates?|students?|must|required|requires?|eligible|seeking)\b", body, re.I
        ):
            continue
        if re.search(
            r"\b(?:major(?:ing)?\s+in\b|majors?\s*[:=]|degree\s+(?:or equivalent\s+)?in\b|"
            r"(?:BS|BA|BSc|MS|MSc|PhD)\s+in\b|field(?:s)?\s+of\s+study\b)|"
            r"\b(?:engineering|science|physics|math(?:ematics)?|STEM|business|economics|"
            r"chemistry|biology|arts|humanities)\b[^.\n]{0,60}\bmajor(?:s)?\b"
            r"(?=\s*(?:$|[.,;:/]|only\b|required\b|preferred\b|students?\b|is\b|are\b))",
            statement,
            re.I,
        ) or re.search(
            r"\b(?:[a-z]+ engineering|computer science|physics|mathematics|chemistry|biology)"
            r"\s+(?:only|required)\b",
            statement,
            re.I,
        ):
            matches.append(statement)
    return _bounded_statements(matches)


class DescriptionFacts(TypedDict):
    source_constraints: list[dict[str, Any]] | None
    class_year_language: str | None
    graduation_window_language: str | None
    major_language: str | None
    work_auth_language: str | None
    compensation_text: str | None
    relocation_text: str | None
    experience_requirement_text: str | None
    requirements_text: str | None
    deadline: str | None
    required_degree: str | None
    preferred_degree: str | None


@lru_cache(maxsize=64)
def decoded_text(text: str | None) -> str:
    """Decode nested entity escapes, remove executable markup, preserve blocks.

    Pure function of its input. Adapters decode the same posting several times
    (facts, location, excerpt, routing), so a small cache avoids re-parsing HTML.
    """
    value = text or ""
    for _ in range(3):
        decoded = html.unescape(value)
        if decoded == value:
            break
        value = decoded
    if "<" not in value:
        return "\n".join(re.sub(r"\s+", " ", line).strip() for line in value.splitlines() if line.strip())
    soup = BeautifulSoup(value, "html.parser")
    for element in soup(["script", "style"]):
        element.decompose()
    for element in soup.find_all(["p", "li", "div", "br", "h1", "h2", "h3", "h4"]):
        element.insert_before("\n")
        element.insert_after("\n")
    return "\n".join(
        re.sub(r"\s+", " ", line).strip() for line in soup.get_text().splitlines() if line.strip()
    )


def description_location(content: str | None) -> str | None:
    """Use explicitly labeled locations only; never geocode or guess a city."""
    locations = []
    for line in decoded_text(content).splitlines():
        match = re.fullmatch(r"(?:job |work |office )?location\s*:\s*(.{1,200})", line, re.I)
        if match:
            locations.append(match[1].strip())
    return "; ".join(dict.fromkeys(locations))[:600] or None


def _statements(text: str) -> list[str]:
    statements: list[str] = []
    heading = ""
    for part in source_statements(text):
        part = part.strip()
        if not part:
            continue
        if qualification_heading(part):
            heading = part
            continue
        if re.fullmatch(
            r"(?:responsibilities|what you(?:'|’)ll do|about (?:us|the (?:company|role))|"
            r"benefits|compensation|salary|equal opportunity(?: employer)?):?",
            part,
            re.I,
        ):
            heading = ""
            continue
        statements.append(heading + "\n" + part if heading else part)
    # Explicit requirement sections precede company introductions even when the
    # introduction happens to mention a degree or years of experience.
    return sorted(statements, key=lambda statement: "\n" not in statement)


def _bounded_statements(statements: list[str], limit: int = 600) -> str | None:
    selected: list[str] = []
    length = 0
    for statement in dict.fromkeys(statements):
        remaining = limit - length - (1 if selected else 0)
        if remaining <= 0:
            break
        selected.append(statement[:remaining])
        length += len(selected[-1]) + (1 if len(selected) > 1 else 0)
    return "\n".join(selected) or None


def extract_description(content: str | None, *, qualification_sections: str = "") -> DescriptionFacts:
    """Inspect all available text, prefer separate qualification sections.

    During collection a persistent cache (facts_cache) returns the stored result
    for text already extracted by the same engine code.
    """
    cache = facts_cache.active()
    if cache is None:
        return _extract_description(content, qualification_sections=qualification_sections)
    key = cache.key(content or "", qualification_sections or "")
    cached = cache.get(key)
    if cached is not None:
        return cast(DescriptionFacts, cached)
    facts = _extract_description(content, qualification_sections=qualification_sections)
    cache.put(key, dict(facts))
    return facts


def _nonzero_pay(span: str) -> bool:
    numbers = re.findall(r"\d+(?:,\d{3})*(?:\.\d+)?", span)
    return any(float(value.replace(",", "")) > 0 for value in numbers)


def _clean_pay_context(before: str, span: str, after: str) -> bool:
    if re.search(r"\b(?:million|billion)\b|\d\s*[mb]\b", span + " " + after, re.I):
        return False
    immediate_after = re.split(r"\b(?:plus|and|with)\b|,", after, maxsplit=1, flags=re.I)[0]
    if _NON_WAGE_CONTEXT_RE.search(before) or _NON_WAGE_CONTEXT_RE.search(immediate_after):
        return False
    if _UNCERTAIN_PAY_RE.search(before) or _UNCERTAIN_PAY_RE.search(immediate_after):
        return False
    wage_label = re.search(r"\b(?:salary|wage|hourly|base\s+pay|compensation)\b", before, re.I)
    if (_BENEFITS_PREFIX_RE.search(before) and not wage_label) or _BENEFITS_PREFIX_RE.search(immediate_after):
        return False
    return _nonzero_pay(span)


def reliable_pay(text: str | None) -> str | None:
    """Return a single reliable wage/stipend with its unit, omitting uncertain pay and non-wage amounts."""
    if not text or not text.strip():
        return None
    cleaned = decoded_text(text)
    for sentence in re.split(
        r"[\n;]+|(?<!\d)(?<!\bapprox)(?<!\bApprox)(?<!\bAPPROX)(?<!\best)(?<!\bEst)(?<!\bca)(?<!\bCa)\.(?!\d)",
        cleaned,
    ):
        sentence = sentence.strip()
        if not sentence:
            continue
        if _BENEFITS_PREFIX_RE.match(sentence) and not re.search(
            r"\b(?:salary|wage|hourly|base\s+pay|compensation)\b", sentence, re.I
        ):
            continue
        for clause in re.split(r",\s+(?=[A-Za-z])", sentence):
            clause = clause.strip()
            if not clause:
                continue
            match = _SUFFIX_PAY_RE.search(clause)
            if match:
                span = " ".join(match.group(1).split())
                if _clean_pay_context(clause[: match.start()], span, clause[match.end() :]):
                    return span
            prefix_match = _PREFIX_UNIT_PAY_RE.search(clause)
            if prefix_match:
                unit_key = prefix_match.group(1).casefold()
                amount = " ".join(prefix_match.group(2).split())
                unit = _UNIT_NORMALIZED.get(unit_key)
                if unit and _clean_pay_context(
                    clause[: prefix_match.start()], amount, clause[prefix_match.end() :]
                ):
                    return f"{amount}{unit}"
    return None


def _clean_bound_text(text: str, limit: int) -> str | None:
    normalized = re.sub(r"\s+", " ", text).strip()
    if not normalized:
        return None
    if len(normalized) <= limit:
        return normalized
    clipped = normalized[: limit - 3].rstrip()
    if " " in clipped:
        clipped = clipped.rsplit(" ", 1)[0].rstrip(" ,;:-")
    return (clipped or normalized[: limit - 3].rstrip()) + "..."


def extract_work_excerpt(
    content: str | None, *, responsibility_sections: str = "", limit: int = 600
) -> str | None:
    """Prefer a source excerpt about responsibilities and the actual work."""
    combined = "\n".join(
        part for part in (decoded_text(responsibility_sections), decoded_text(content)) if part
    )
    if not combined:
        return None
    in_work_section = bool(responsibility_sections.strip())
    work_lines: list[str] = []
    for part in source_statements(combined):
        part = part.strip()
        if not part:
            continue
        if qualification_heading(part) or _NON_WORK_HEADING_RE.fullmatch(part.rstrip(":")):
            in_work_section = False
            continue
        if _WORK_HEADING_RE.fullmatch(part.rstrip(":")):
            in_work_section = True
            continue
        inline = re.match(rf"^({_WORK_HEADING_RE.pattern})\s*:\s*(.+)$", part, re.I)
        if inline:
            in_work_section = True
            body = inline.group(2).strip()
            if body and not _NON_WAGE_CONTEXT_RE.search(body):
                work_lines.append(body)
            continue
        if (
            in_work_section
            and not _NON_WAGE_CONTEXT_RE.search(part)
            and not re.search(r"\bequal opportunity\b|\baccommodation\b", part, re.I)
        ):
            work_lines.append(part)
    if work_lines:
        return _clean_bound_text(" ".join(dict.fromkeys(work_lines)), limit)

    fallback_lines: list[str] = []
    for part in source_statements(combined):
        part = part.strip()
        if not part or qualification_heading(part) or _NON_WORK_HEADING_RE.fullmatch(part.rstrip(":")):
            continue
        if _NON_WAGE_CONTEXT_RE.search(part) or _REQUIREMENT.search(part):
            continue
        if _WORK_ACTION_RE.search(part):
            fallback_lines.append(part)
    if fallback_lines:
        return _clean_bound_text(" ".join(dict.fromkeys(fallback_lines)), limit)
    return None


_LISTED_LABELS = "Organization|Role|Program|Amount|Eligibility|Deadline|Type|Location|Date Posted|State|Field"


def _listed_entry(text: str) -> str | None:
    """What a list's entry of labelled fields says the role is; None for any other text.

    The rest of its fields, such as status and organization, have their own place in the app.
    """
    if not re.match(r"\s*Status:.*\bOrganization:", text, re.S):
        return None
    for name in ("Type", "Eligibility"):
        field = re.search(rf"\b{name}:\s*(.+?)(?=\s+(?:{_LISTED_LABELS}):|\Z)", text, re.S)
        if field:
            return field[1].strip(" —-\n")
    return ""


def work_summary(candidate: dict[str, Any], *, limit: int = 240) -> str | None:
    """Concise summary of the actual work for opportunity cards."""
    explicit = candidate.get("work_summary")
    if isinstance(explicit, str) and explicit.strip():
        return _clean_bound_text(decoded_text(explicit), limit)
    excerpt = candidate.get("description_excerpt")
    requirements = decoded_text(str(candidate.get("requirements_text") or ""))
    listed = _listed_entry(
        decoded_text(excerpt) if isinstance(excerpt, str) and excerpt.strip() else requirements
    )
    if listed is not None:
        return _clean_bound_text(listed, limit)
    if isinstance(excerpt, str) and excerpt.strip():
        own = " ".join(decoded_text(excerpt).split()).removesuffix("...").strip()
        if own and " ".join(requirements.split()).startswith(own):
            excerpt = None  # Only the start of the requirements, headings and all.
    if isinstance(excerpt, str) and excerpt.strip():
        focused = extract_work_excerpt(excerpt, limit=limit)
        if focused:
            return focused
        stripped = re.sub(rf"^({_WORK_HEADING_RE.pattern})\s*:\s*", "", decoded_text(excerpt), flags=re.I)
        return _clean_bound_text(stripped, limit)
    # Each requirement is stored under its section's heading; a line that repeats is one of those.
    lines = [line.strip() for line in requirements.splitlines() if line.strip()]
    return _clean_bound_text("\n".join(line for line in lines if lines.count(line) == 1), limit)


def _extract_description(content: str | None, *, qualification_sections: str = "") -> DescriptionFacts:
    full = decoded_text(content)
    qualifications = decoded_text(qualification_sections)
    statements = _statements(qualifications) + _statements(full)
    section_statements = [statement for statement in statements if "\n" in statement]
    requirement_statements = (
        section_statements
        + [
            statement
            for statement in statements
            if "\n" not in statement
            and re.search(r"\b(?:must|required|minimum|eligible|eligibility)\b", statement, re.I)
        ]
        if section_statements
        else [statement for statement in statements if _REQUIREMENT.search(statement)]
    )
    result: dict[str, Any] = {
        "source_constraints": parse_constraints("\n".join(statements)) if full or qualifications else None
    }
    for field, pattern in _FACT_PATTERNS.items():
        inputs = requirement_statements if field == "experience_requirement_text" else statements
        matches = [statement for statement in inputs if re.search(pattern, statement, re.I)]
        if field == "experience_requirement_text":
            # Optional experience is not a minimum requirement.
            matches = [statement for statement in matches if not _optional_statement(statement)]
        result[field] = _bounded_statements(matches)
    result["compensation_text"] = reliable_pay("\n".join(statements))
    result["requirements_text"] = _bounded_statements(requirement_statements, 2400)
    result["major_language"] = academic_major_language("\n".join(requirement_statements))
    # Degree statements at the end of long qualification lists must survive the
    # bounded public requirements excerpt. No full description is persisted.
    from .models import RawOpportunity
    from .routing import normalize_routing_fields

    routing = normalize_routing_fields(
        RawOpportunity(
            title="",
            canonical_url="",
            requirements_text="\n".join(requirement_statements),
            source_constraints=result["source_constraints"],
        )
    )
    for field in ("required_degree", "preferred_degree"):
        result[field] = routing[field] if routing[field] != "unknown" else None
    result["deadline"] = None
    deadlines: set[str] = set()
    for statement in statements:
        if not re.search(
            r"(?:application|apply|applications)[^.\n]{0,60}(?:deadline|due|by|until)|application deadline",
            statement,
            re.I,
        ):
            continue
        for match in re.finditer(r"\b\d{4}-\d{2}-\d{2}\b|\b[A-Z][a-z]+\s+\d{1,2},?\s+\d{4}\b", statement):
            value = match.group(0)
            for fmt in ("%Y-%m-%d", "%B %d, %Y", "%B %d %Y", "%b %d, %Y", "%b %d %Y"):
                try:
                    parsed = datetime.strptime(value, fmt).date()
                    if date(1900, 1, 1) <= parsed <= date(2200, 1, 1):
                        deadlines.add(parsed.isoformat())
                    break
                except ValueError:
                    continue
    if len(deadlines) == 1:
        result["deadline"] = deadlines.pop()
    return cast(DescriptionFacts, result)
