"""Facts the app computes for every Find candidate, and whether they agree with the request.

The facts are inputs to the AI review and to the no-AI result, never filters on what was
gathered: every candidate stays in the run with its facts. They are computed from the role's
own title, posting and stated location, never from the company's description, so a sales role
at a hardware company is a sales role.

- **Role type**: intern, co-op, new grad, entry level, experienced or unknown, from the title,
  then from a stated engagement type. "New Grad", "Graduate", "Senior", "II/III" and "Staff"
  are not internships.
- **Field**: from the title and the posting's requirements.
- **Location**: the posting's own place when it states one, and a metro area from a small
  table, with neighbouring metros.
- **Pay**, as the source states it; **opening state**, as computed by the search.
- **Experience**: which of the student's records support it, from `fit.explain`.
"""

from __future__ import annotations

import re
from datetime import date
from functools import lru_cache
from typing import Any

from .finder import Filters, interest_hits, location_match, term_match
from .posting_dates import age_days

ROLE_TYPES = ("intern", "co-op", "new-grad", "entry-level", "experienced", "unknown")
TYPE_LABELS = {
    "intern": "internship",
    "co-op": "co-op",
    "new-grad": "new-grad role",
    "entry-level": "entry-level role",
    "experienced": "experienced role",
    "unknown": "role type not stated",
}
# Kinds of opportunity a request can name, and the role types that agree with each.
WANTED_TYPES = {
    "internship": {"intern", "co-op"},
    "co-op": {"co-op", "intern"},
}
_COOP = re.compile(r"\bco-?op\b", re.I)
_INTERN = re.compile(r"\binterns?\b|\binternships?\b", re.I)
_NEW_GRAD = re.compile(
    r"\bnew[- ]?grad(?:uate)?s?\b|\b(?:recent |university |college )?graduate\b|\bcampus hire\b|"
    r"\bearly career\b|\brotational program\b",
    re.I,
)
_EXPERIENCED = re.compile(
    r"\b(?:senior|sr\.?|staff|principal|lead|manager|director|head of|architect|distinguished)\b|"
    r"\b(?:ii|iii|iv|v)\b|\blevel [2-9]\b|\b[2-9]\+? years\b",
    re.I,
)
_ENTRY = re.compile(
    r"\bentry[- ]level\b|\bjunior\b|\bjr\.?\b|\bassociate\b|\b(?:engineer|developer|analyst) i\b", re.I
)

FIELDS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "hardware",
        re.compile(
            r"\b(?:hardware|analog|mixed[- ]signal|circuits?|pcb|asic|fpga|rf|electrical|silicon|"
            r"semiconductor|power electronics|embedded|firmware|vlsi|chip|board design)\b",
            re.I,
        ),
    ),
    (
        "software",
        re.compile(
            r"\b(?:software|backend|back-end|frontend|front-end|full[- ]stack|swe|web developer)\b", re.I
        ),
    ),
    ("data", re.compile(r"\b(?:data|machine learning|ml|artificial intelligence|analytics|ai)\b", re.I)),
    (
        "go-to-market",
        re.compile(
            r"\b(?:gtm|go[- ]to[- ]market|sales|marketing|growth|business development|account executive|"
            r"partnerships|customer success|solutions engineer)\b",
            re.I,
        ),
    ),
    ("consulting", re.compile(r"\b(?:consult(?:ing|ant)?|strategy)\b", re.I)),
    (
        "finance",
        re.compile(r"\b(?:finance|financial|investment|banking|trading|quant(?:itative)?|equity)\b", re.I),
    ),
    ("mechanical", re.compile(r"\b(?:mechanical|manufacturing|cad|thermal|structures)\b", re.I)),
    ("research", re.compile(r"\b(?:research|researcher|scientist|lab)\b", re.I)),
    ("design", re.compile(r"\b(?:designer|ux|ui|product design|graphic)\b", re.I)),
    ("operations", re.compile(r"\b(?:operations|supply chain|logistics|program manager)\b", re.I)),
)

# A small local table of metro areas. A longer name wins over a shorter one ("La Jolla" over "LA").
METROS: dict[str, tuple[str, ...]] = {
    "Greater Los Angeles": (
        "los angeles",
        "la",
        "l.a.",
        "long beach",
        "el segundo",
        "torrance",
        "pasadena",
        "glendale",
        "burbank",
        "santa monica",
        "culver city",
        "hawthorne",
        "inglewood",
        "carson",
        "gardena",
        "manhattan beach",
        "redondo beach",
        "playa vista",
        "marina del rey",
        "van nuys",
        "chatsworth",
        "sherman oaks",
        "north hollywood",
        "santa clarita",
        "valencia",
        "calabasas",
        "thousand oaks",
        "westlake village",
        "camarillo",
        "simi valley",
        "pomona",
        "west covina",
        "downey",
        "alhambra",
        "monrovia",
        "azusa",
        "whittier",
        "cerritos",
        "lakewood",
        "compton",
        "el monte",
        "san fernando",
    ),
    "Orange County": (
        "orange county",
        "irvine",
        "anaheim",
        "santa ana",
        "costa mesa",
        "newport beach",
        "huntington beach",
        "fullerton",
        "tustin",
        "lake forest",
        "mission viejo",
        "fountain valley",
        "aliso viejo",
        "laguna hills",
        "laguna niguel",
        "yorba linda",
        "brea",
        "garden grove",
        "cypress",
        "buena park",
    ),
    "Inland Empire": (
        "inland empire",
        "riverside",
        "san bernardino",
        "ontario",
        "rancho cucamonga",
        "corona",
        "temecula",
        "fontana",
        "redlands",
        "chino",
        "moreno valley",
    ),
    "San Diego": (
        "san diego",
        "carlsbad",
        "la jolla",
        "oceanside",
        "escondido",
        "chula vista",
        "sorrento valley",
        "poway",
        "san marcos",
        "del mar",
    ),
    "Bay Area": (
        "bay area",
        "san francisco",
        "sf",
        "oakland",
        "berkeley",
        "san jose",
        "palo alto",
        "mountain view",
        "sunnyvale",
        "santa clara",
        "menlo park",
        "redwood city",
        "fremont",
        "cupertino",
        "milpitas",
        "san mateo",
        "south san francisco",
        "emeryville",
        "hayward",
        "pleasanton",
        "livermore",
        "foster city",
    ),
}
ADJACENT: dict[str, frozenset[str]] = {
    "Greater Los Angeles": frozenset({"Orange County", "Inland Empire"}),
    "Orange County": frozenset({"Greater Los Angeles", "Inland Empire", "San Diego"}),
    "Inland Empire": frozenset({"Greater Los Angeles", "Orange County", "San Diego"}),
    "San Diego": frozenset({"Orange County", "Inland Empire"}),
    "Bay Area": frozenset(),
}
_BROAD = {"california", "southern california", "socal", "northern california", "norcal"}
# Names that also mean something else in lowercase text are only read with a capital letter.
_CASE_SENSITIVE = {"la", "sf", "ontario", "corona", "orange", "carson", "valencia"}


# A place's qualifier after a comma: a California one keeps its metro; any other state, province
# or country means another place with the same name ("Pasadena, TX", "Toronto, Ontario").
_CALIFORNIA = {"ca", "calif", "calif.", "california", "us", "usa", "u.s.", "united states"}
_STATE_CODES = {
    "al", "ak", "az", "ar", "co", "ct", "de", "dc", "fl", "ga", "hi", "id", "il", "in", "ia", "ks",
    "ky", "la", "me", "md", "ma", "mi", "mn", "ms", "mo", "mt", "ne", "nv", "nh", "nj", "nm", "ny",
    "nc", "nd", "oh", "ok", "or", "pa", "ri", "sc", "sd", "tn", "tx", "ut", "vt", "va", "wa", "wv",
    "wi", "wy", "pr", "on", "bc", "ab", "qc", "mb", "sk", "ns", "nb", "uk",
}  # fmt: skip
_REGIONS = {
    "alabama", "alaska", "arizona", "arkansas", "colorado", "connecticut", "delaware", "florida",
    "georgia", "hawaii", "idaho", "illinois", "indiana", "iowa", "kansas", "kentucky", "louisiana",
    "maine", "maryland", "massachusetts", "michigan", "minnesota", "mississippi", "missouri",
    "montana", "nebraska", "nevada", "new hampshire", "new jersey", "new mexico", "new york",
    "north carolina", "north dakota", "ohio", "oklahoma", "oregon", "pennsylvania", "rhode island",
    "south carolina", "south dakota", "tennessee", "texas", "utah", "vermont", "virginia",
    "washington", "west virginia", "wisconsin", "wyoming", "district of columbia", "puerto rico",
    "ontario", "british columbia", "alberta", "quebec", "manitoba", "saskatchewan", "nova scotia",
    "canada", "mexico", "united kingdom", "england", "germany", "france", "india", "china", "japan",
    "singapore", "israel", "australia", "ireland", "netherlands", "taiwan", "korea", "south korea",
}  # fmt: skip


_US_STATES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA",
    "colorado": "CO", "connecticut": "CT", "delaware": "DE", "florida": "FL", "georgia": "GA",
    "hawaii": "HI", "idaho": "ID", "illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS",
    "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD", "massachusetts": "MA",
    "michigan": "MI", "minnesota": "MN", "mississippi": "MS", "missouri": "MO", "montana": "MT",
    "nebraska": "NE", "nevada": "NV", "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM",
    "new york state": "NY", "north carolina": "NC", "north dakota": "ND", "ohio": "OH",
    "oklahoma": "OK", "oregon": "OR", "pennsylvania": "PA", "rhode island": "RI",
    "south carolina": "SC", "south dakota": "SD", "tennessee": "TN", "texas": "TX", "utah": "UT",
    "vermont": "VT", "virginia": "VA", "washington state": "WA", "west virginia": "WV",
    "wisconsin": "WI", "wyoming": "WY",
}  # fmt: skip


@lru_cache(maxsize=50_000)
def in_region(wanted: str, place: str) -> bool | None:
    """Whether a place is in a whole state or part of California a request names, or None when the
    request names something else. "California" takes in "Costa Mesa, CA" and "San Francisco"."""
    region = re.sub(r",?\s*(?:usa?|u\.s\.|united states)$", "", wanted.strip().lower())
    region = {"socal": "southern california", "norcal": "northern california"}.get(region, region)
    if region in {"southern california", "northern california"}:
        metros = metros_in(place)
        if re.search(rf"(?<![a-z]){region}(?![a-z])", place, re.I):
            return True
        north = region.startswith("north")
        return any((metro == "Bay Area") == north for metro in metros)
    code = _US_STATES.get(region)
    if code is None:
        return None
    name = region.removesuffix(" state")
    if re.search(rf",\s*{code}(?![\w])|^{code}(?![\w])|(?<![\w]){code}\s*[-–(]", place):
        return True
    if re.search(rf"(?<![a-z]){name}(?![a-z])", place, re.I):
        return True
    return code == "CA" and bool(metros_in(place))


@lru_cache(maxsize=50_000)
def remote_elsewhere(place: str) -> bool:
    """Whether a remote role says it's only for another state or country: "Remote - Texas"."""
    words = re.sub(r"[^a-z ]", " ", place.lower())
    if re.search(r"\b(?:us|usa|united states|california|anywhere|north america)\b|u\.s\.", place, re.I):
        return False
    abroad = (
        r"spain|portugal|poland|brazil|argentina|colombia|philippines|romania|italy|emea|europe|latam|apac"
    )
    named = "|".join(re.escape(name) for name in sorted(_REGIONS, key=len, reverse=True))
    return bool(re.search(rf"\b(?:{named}|{abroad})\b", words))


def _elsewhere(segment: str) -> bool:
    """Whether one place ("City, ST" or "City, Region") names a state or country other than California."""
    if "," not in segment:
        return False
    parts = [part.strip().strip(".").lower() for part in segment.split(",")[1:] if part.strip()]
    qualifiers = [re.sub(r"\s+", " ", re.sub(r"[^a-z. ]", " ", part)).strip() for part in parts]
    named = [part for part in qualifiers if part in _STATE_CODES or part in _REGIONS or part in _CALIFORNIA]
    return bool(named) and not any(part in _CALIFORNIA for part in named)


def _california_parts(text: str) -> str:
    """The text without places that name another state or country, one place per line or `;`."""
    segments = re.split(r"[;|\n/]+|\s+(?:or|and)\s+", text)
    return " ; ".join(segment for segment in segments if not _elsewhere(segment))


def _place_hits(text: str) -> list[tuple[int, int, str, str]]:
    hits = []
    for metro, names in METROS.items():
        for name in names:
            flags = 0 if name in _CASE_SENSITIVE else re.I
            pattern = re.escape(name.upper() if name in {"la", "sf"} else name)
            if name in _CASE_SENSITIVE and name not in {"la", "sf"}:
                pattern = re.escape(name.title())
            for match in re.finditer(rf"(?<![\w.]){pattern}(?![\w])", text, flags):
                hits.append((match.start(), match.end(), metro, name))
    return hits


def metros_in(text: str | None) -> list[str]:
    """Every metro the text names, longest name first where two overlap.

    The metros are all in California, so a place that names another state or country never
    counts: "New Orleans, LA" is Louisiana and "Riverside, IL" is Illinois. "LA" alone, or as in
    "LA area", is Los Angeles.
    """
    if not text:
        return []
    text = _california_parts(text)
    hits = sorted(_place_hits(text), key=lambda hit: (-(hit[1] - hit[0]), hit[0]))
    taken: list[tuple[int, int]] = []
    found: list[str] = []
    for start, end, metro, _name in hits:
        if any(start < other_end and end > other_start for other_start, other_end in taken):
            continue
        taken.append((start, end))
        if metro not in found:
            found.append(metro)
    return found


def metro_of(text: str | None) -> str | None:
    found = metros_in(text)
    return found[0] if len(found) == 1 else (found[0] if found else None)


def known_place(text: str) -> str | None:
    """A city or region the request names in any case, after "in", "near" or "around"."""
    match = re.search(r"\b(?:near|in|around|based in)\s+([a-z][a-z .'-]{1,40})", text, re.I)
    if not match:
        return None
    tail = match.group(1).lower()
    for broad in sorted(_BROAD, key=len, reverse=True):
        if tail.startswith(broad):
            return broad.title() if broad not in {"socal", "norcal"} else broad
    for names in METROS.values():
        for name in sorted(names, key=len, reverse=True):
            if name in _CASE_SENSITIVE:
                continue
            if re.match(rf"{re.escape(name)}\b", tail):
                return name.title()
    return None


_STATED_PLACE = re.compile(
    r"^\s*(?:location|located in|office|based in|where)\s*[:\-]\s*(.{2,80}?)\s*$", re.I | re.M
)
_CITY_STATE = re.compile(r"^\s*([A-Z][A-Za-z.' ]{1,40}),\s*(CA|California|[A-Z]{2})\b(?:[^\n]{0,30})$", re.M)


def stated_location(text: str | None) -> str | None:
    """The place a posting or a role's own lines state, like "Location: El Segundo, CA"."""
    if not text:
        return None
    match = _STATED_PLACE.search(text)
    if match:
        return match.group(1).strip(" .")[:80]
    match = _CITY_STATE.search(text)
    if match:
        return f"{match.group(1).strip()}, {match.group(2)}"
    if re.search(r"^\s*(?:fully )?remote\s*$", text, re.I | re.M):
        return "Remote"
    return None


def role_type(result: dict[str, Any]) -> str:
    if result.get("kind") != "role":
        return "unknown"
    title = str(result.get("title") or "")
    if _COOP.search(title):
        return "co-op"
    if _INTERN.search(title):
        return "intern"
    if _NEW_GRAD.search(title):
        return "new-grad"
    if _EXPERIENCED.search(title):
        return "experienced"
    if _ENTRY.search(title):
        return "entry-level"
    engagement = str(result.get("engagement") or "unknown").lower()
    if engagement in {"internship", "intern"}:
        return "intern"
    if engagement == "co-op":
        return "co-op"
    if engagement in {"new-grad", "new grad"}:
        return "new-grad"
    # What the collection read from the posting's text, when the title doesn't say.
    if (stage := result.get("career_stage")) in {"new-grad", "entry-level", "experienced"}:
        return str(stage)
    return "unknown"


def fields_of(*texts: Any) -> list[str]:
    body = " ".join(str(text or "") for text in texts)
    return [name for name, pattern in FIELDS if pattern.search(body)]


def experience(fit: dict[str, Any] | None) -> list[str]:
    """The student's records that support this result: approved projects and profile facts."""
    used: list[str] = []
    for item in (fit or {}).get("items") or []:
        evidence = item.get("profile_evidence") or {}
        if item.get("status") == "supported" and evidence.get("kind") in {"project", "profile"}:
            title = str(evidence.get("title") or "").strip()
            if title and title not in used:
                used.append(title)
    return used


def facts(result: dict[str, Any], filters: Filters) -> dict[str, Any]:
    """The facts attached to one candidate. They inform the review; they never remove a candidate."""
    own = result.get("own_location")
    location = own or result["evidence"]["location"]["value"]
    pay = result.get("pay")
    kind = role_type(result)
    return {
        "role_type": kind if result.get("kind") == "role" else "company",
        "fields": fields_of(result.get("title"), result.get("requirements_text"))
        if result.get("kind") == "role"
        else fields_of(result["evidence"]["work"]["value"]),
        "location": location,
        "location_source": "posting" if own else "company" if result.get("origin") == "web" else "listing",
        "metro": metro_of(location) if location and location != "unknown" else None,
        "remote": bool(re.search(r"\bremote\b", str(location), re.I)),
        "pay": pay["text"] if isinstance(pay, dict) else None,
        "opening": result.get("opening", "unknown"),
        "term": result.get("term") or "unknown",
        "experience": experience(result.get("fit")),
        # Only a date the posting or its board states; first seen is kept apart.
        "posted": result.get("posted_date"),
        "age_days": age_days(result.get("posted_date"), date.today()),
        "first_seen": result.get("first_seen"),
    }


def wanted_metro(filters: Filters) -> str | None:
    return metro_of(filters.location) if filters.location else None


def disagreements(result: dict[str, Any], filters: Filters) -> list[str]:
    """Each part of the request this candidate's facts don't agree with, in plain words.

    An empty list means every stated part agrees. A term the posting doesn't state is allowed,
    because few postings state one in a form the app can read; a type or place it doesn't state
    is not, so a role with no stated type never passes as an internship.
    """
    fact = result.get("facts") or facts(result, filters)
    reasons: list[str] = []
    if result.get("opening") == "closed":
        reasons.append("closed")
    if result.get("kind") == "role":
        wanted = (
            set().union(*(WANTED_TYPES.get(kind, set()) for kind in filters.engagement))
            if filters.engagement
            else set()
        )
        if wanted and fact["role_type"] not in wanted:
            reasons.append("another role type" if fact["role_type"] != "unknown" else "role type not stated")
        if filters.level == "beginner" and fact["role_type"] == "experienced":
            reasons.append("needs more experience")
        if term_match(filters.term, result.get("term")) == "mismatch":
            reasons.append("another term")
    if filters.location:
        reasons += _place_disagreement(fact, filters)
    topics = [*filters.interests, *([filters.category] if filters.category else [])]
    if topics and result.get("kind") == "role":
        own = [result.get("title"), result.get("requirements_text")]
        topical = interest_hits(topics, *own)
        shared = set(fields_of(*topics)) & set(fact["fields"])
        if not topical and not shared:
            reasons.append("another field")
    return reasons


def _place_disagreement(fact: dict[str, Any], filters: Filters) -> list[str]:
    location = str(fact.get("location") or "unknown")
    wanted = wanted_metro(filters)
    if location == "unknown":
        return ["location not stated"]
    if filters.location and filters.location.lower() == "remote":
        return [] if fact["remote"] else ["not remote"]
    if wanted and fact.get("metro"):
        return [] if fact["metro"] == wanted else ["outside the area"]
    if fact["remote"]:
        return []
    found = {"match": [], "unknown": ["location not stated"]}
    return found.get(location_match(filters.location, location), ["outside the area"])


def nearby(fact: dict[str, Any], filters: Filters) -> bool:
    """A neighbouring metro of the requested one, worth a look but not a match."""
    wanted = wanted_metro(filters)
    return bool(wanted and fact.get("metro") in ADJACENT.get(wanted, frozenset()))
