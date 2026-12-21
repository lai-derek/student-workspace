"""Everyday words a student asks with, and the words their notes and sources tend to use.

Keyword search finds a note only when the question shares its words. A student asks "how
much will it cost?" while the note says "fees" and "tuition"; asks about going "overseas"
while the note says "study abroad" or "exchange". This small local thesaurus widens a
query with such related words. It is general to student life, not to any one workspace,
runs entirely on this computer and needs no model or download.

Each group is a set of words or short phrases that stand in for one another. A query word
in a group brings in the group's other members; matches on the student's own words still
rank first (see `search.keyword_passages`).
"""

from __future__ import annotations

import re

GROUPS: tuple[tuple[str, ...], ...] = (
    # money
    (
        "cost",
        "costs",
        "price",
        "fee",
        "fees",
        "tuition",
        "expense",
        "expenses",
        "budget",
        "afford",
        "pay",
        "paying",
        "money",
        "charges",
        "spend",
    ),
    ("scholarship", "grant", "financial aid", "aid", "award", "stipend", "funding", "fellowship"),
    ("income", "wage", "wages", "salary", "paycheck", "earnings", "pay"),
    ("savings", "529", "college savings", "account"),
    # study abroad and travel
    ("abroad", "overseas", "international", "exchange", "foreign", "another country", "outside the country"),
    ("travel", "trip", "vacation", "holiday", "leisure", "flight", "flights"),
    ("visa", "passport", "permit", "immigration", "entry requirements"),
    ("program", "programme", "scheme", "track"),
    # classes and enrollment
    ("class", "classes", "course", "courses", "lecture", "section", "seminar"),
    (
        "enroll",
        "enrol",
        "enrollment",
        "register",
        "registration",
        "sign up",
        "add",
        "seat",
        "waitlist",
        "permission number",
        "petition",
    ),
    ("load", "workload", "units", "credits", "schedule", "course load", "unit load"),
    ("semester", "term", "quarter", "session"),
    ("grades", "gpa", "transcript", "marks"),
    ("graduate degree", "grad school", "master", "masters", "ms", "phd", "doctorate", "postgraduate"),
    ("major", "minor", "degree", "concentration", "program of study"),
    ("professor", "instructor", "faculty", "lecturer", "teacher"),
    ("advisor", "adviser", "counselor", "counsellor", "mentor"),
    ("deadline", "due date", "due", "cutoff", "closes"),
    ("exam", "test", "midterm", "final", "assessment", "quiz"),
    # work and careers
    ("job", "jobs", "work", "employment", "position", "role", "career", "occupation", "gig"),
    ("internship", "internships", "intern", "co-op", "placement", "summer job"),
    ("resume", "résumé", "cv"),
    ("interview", "interviews", "screening", "recruiter"),
    ("recommendation", "reference", "letter of recommendation", "referee"),
    ("on-campus job", "work-study", "work study", "student job", "campus job"),
    ("semiconductor", "chip", "chips", "silicon", "ic", "integrated circuit"),
    ("second year", "sophomore", "second-year"),
    ("first year", "freshman", "first-year"),
    # experiences and stories
    (
        "fix",
        "fixed",
        "repair",
        "repaired",
        "debug",
        "debugged",
        "troubleshoot",
        "broke",
        "broken",
        "failure",
        "failed",
    ),
    ("pressure", "deadline", "urgent", "crunch", "last minute"),
    ("teach", "taught", "tutor", "tutoring", "mentor", "mentoring", "explain", "help learn", "coach"),
    ("lead", "led", "leader", "leadership", "managed", "organized"),
    ("team", "club", "group", "organization", "society", "squad"),
    ("replace", "replacement", "successor", "handover", "hand off", "take over"),
    # housing and living
    ("housing", "apartment", "place", "room", "dorm", "residence", "flat"),
    ("rent", "lease", "sublet", "sublease", "tenant", "landlord", "renter"),
    ("leave", "leaving", "away", "gone", "absence", "depart"),
    # health and wellbeing
    ("medicine", "medication", "medications", "prescription", "drug", "drugs", "pharmacy", "pills"),
    ("health insurance", "insurance", "coverage", "medical coverage", "health plan"),
    ("doctor", "clinic", "medical", "health"),
    ("stress", "burnout", "overwhelmed", "exhausted", "too much", "heavy", "mental health"),
    ("rules", "laws", "law", "regulations", "banned", "allowed", "prohibited", "restricted"),
    # people
    ("talk", "speak", "contact", "ask", "chat", "reach out", "connect"),
    ("alumni", "alumnus", "returnee", "returnees", "former student"),
    ("goal", "goals", "aim", "plan", "want", "hope", "ambition"),
    ("other ways", "alternative", "alternatives", "instead", "options", "another way"),
)

_WORD = re.compile(r"\w+")


def _key(text: str) -> tuple[str, ...]:
    return tuple(_WORD.findall(text.casefold()))


_INDEX: dict[tuple[str, ...], set[tuple[str, ...]]] = {}
for _group in GROUPS:
    _members = {_key(member) for member in _group}
    for _member in _members:
        _INDEX.setdefault(_member, set()).update(_members - {_member})


def related(query: str, limit: int = 40) -> list[str]:
    """Words and phrases related to the query's own, none already in it, as FTS5 search terms.

    Phrases of two or three words in the query are looked up as well as single words.
    """
    asked = _key(query)
    present = set(asked)
    found: list[tuple[str, ...]] = []
    for size in (3, 2, 1):
        for start in range(len(asked) - size + 1):
            for member in sorted(_INDEX.get(asked[start : start + size], ())):
                if member not in found and not set(member) <= present:
                    found.append(member)
    return [" ".join(member) for member in found][:limit]
