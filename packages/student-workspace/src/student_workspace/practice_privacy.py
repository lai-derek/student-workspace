"""Recognize private declarations in Interview Prep text."""

from __future__ import annotations

import re
import unicodedata

# Discard sensitive declarations as a whole. Their values may be prose or appear on the next line.
_PRIVATE = re.compile(
    r"\b(?:ssn|social security|itin|taxpayer|tax (?:return|form|document)|national (?:id|identifier)|"
    r"passport|driver.s licen[cs]e|identity document|(?:state|government|student) (?:id|number)|"
    r"(?:bank|routing|account|card) number|bank account|(?:credit|debit|payment) card|"
    r"payment (?:details|information)|"
    r"immigration|visa (?:status|number)|work authori[sz]ation|authorized to work|right to work|"
    r"citizenship|citizen of|(?:u\.?s\.?|american) citizen|nationality|sponsorship|"
    r"national insurance|(?:date|place) of birth|birth ?date|birthday|"
    r"criminal (?:record|history)|arrest|convict(?:ion|ed)|background check|"
    r"medical (?:record|history|condition|details|diagnosis)|diagnosed with|my (?:disability|condition)|"
    r"disabilit(?:y|ies)(?: (?:status|details|disclosure))?|"
    r"(?:home|street|mailing) address|postal code|zip code|gpa|grade point average|"
    r"gender|ethnicity|veteran (?:status|disclosure)|demographics|self.identif\w*|"
    r"(?:personal |contact )?information about your health|"
    r"(?:full|legal|first|last|preferred) name)\b",
    re.I,
)
_FIELD = re.compile(
    r"^\s*(?:\W+\s*)?(?:name|address|e-?mail|phone|mobile|health|medical|visa|race|sex|veteran|"
    r"dob|consent|diagnosis|accommodations?|private notes?)\s*(?:[:=]|$)",
    re.I,
)

_CREDENTIAL = (
    r"passwords?|passcodes?|credentials?|(?:secret|api|private)[ _-]keys?|"
    r"security[ _-]answer|2fa(?:[ _-]code)?|verification[ _-]code|"
    r"login[ _-](?:details|secret|credentials?)|(?:access|refresh|auth|bearer)[ _-]tokens?|"
    r"cvv|cvc|pin[ _-]code"
)
# Match declarations anywhere in a line. A credential mention alone is ordinary discussion
# unless it is the entire label or a question asking for the value.
_CREDENTIAL_LABEL = re.compile(
    rf"\b(?:{_CREDENTIAL})\b[\s*_\x60]*"
    r"(?:[:=]|(?:is|are|was|were)\b[\s*_\x60]*[:=]?)[\s*_\x60]*",
    re.I,
)
_CREDENTIAL_QUESTION = re.compile(rf"\b(?:what is|enter|provide|share) (?:your )?(?:{_CREDENTIAL})\??$", re.I)
_CREDENTIAL_NAME = re.compile(rf"(?:(?:the|my|our|your|its|an?)\s+)?(?:{_CREDENTIAL})", re.I)
_CREDENTIAL_VALUE = re.compile(
    r"\b(?:(?:AKIA|ASIA)[0-9A-Z]{16}|gh[pousr]_[a-z0-9_]{12,}|"
    r"eyJ[a-z0-9_-]+\.[a-z0-9_-]+\.[a-z0-9_-]+)\b",
    re.I,
)


def private_declaration(line: str) -> bool | None:
    """Return True for a private label whose value may be on the next line."""
    line = unicodedata.normalize("NFKC", line).strip()
    credential = _CREDENTIAL_LABEL.search(line)
    if credential is not None:
        return credential.end() == len(line)
    if _CREDENTIAL_NAME.fullmatch(line.strip(" –—•*-_?`")) or _CREDENTIAL_QUESTION.search(line):
        return True
    if _CREDENTIAL_VALUE.search(line):
        return False
    label = _FIELD.search(line) or _PRIVATE.search(line)
    if label is None:
        return None
    return line.endswith((":", "?", "=")) or label.group().strip() == line
