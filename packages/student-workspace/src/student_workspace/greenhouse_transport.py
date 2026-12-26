"""Compare a hosted Greenhouse renderer's two request bodies with the approved package."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urljoin, urlsplit

from playwright.sync_api import APIResponse, Request

from . import greenhouse
from .form_browser import MAX_PAYLOAD, _matches, file_entry, request_payload, text_entry
from .state import WorkspaceStateError

JOB_HOSTS = {
    "job-boards.greenhouse.io": "https://boards.greenhouse.io",
    "boards.greenhouse.io": "https://boards.greenhouse.io",
}
STORAGE_HOSTS = {"grnhse-prod-jben-us-west-2.s3.us-west-2.amazonaws.com"}
BASIC = {"first_name", "last_name", "preferred_name", "email", "phone", "resume_text", "cover_letter_text"}
EDUCATION = ("schools", "degrees", "disciplines")
# The city question, the list the page searches for it, and what the page sends for the chosen city.
LOCATION = "candidate-location"
PLACES = "https://api-geocode-earth-proxy.greenhouse.io/v1/autocomplete"
PLACE_NAMES = (
    *("region", "region_a", "macroregion", "macroregion_a"),
    *("country", "country_a", "country_code"),
)
SPOT = ("latitude", "longitude", "country_short_name")
MONTHS = (
    *("january", "february", "march", "april", "may", "june"),
    *("july", "august", "september", "october", "november", "december"),
)
# Each state by its postal code, as an answer may write it.
_CODES = """
al:alabama ak:alaska az:arizona ar:arkansas ca:california co:colorado ct:connecticut de:delaware
fl:florida ga:georgia hi:hawaii id:idaho il:illinois in:indiana ia:iowa ks:kansas ky:kentucky
la:louisiana me:maine md:maryland ma:massachusetts mi:michigan mn:minnesota ms:mississippi
mo:missouri mt:montana ne:nebraska nv:nevada nh:new_hampshire nj:new_jersey nm:new_mexico
ny:new_york nc:north_carolina nd:north_dakota oh:ohio ok:oklahoma or:oregon pa:pennsylvania
ri:rhode_island sc:south_carolina sd:south_dakota tn:tennessee tx:texas ut:utah vt:vermont
va:virginia wa:washington wv:west_virginia wi:wisconsin wy:wyoming
"""
STATES = {pair[:2]: pair[3:].replace("_", " ") for pair in _CODES.split()}
SCHOOLING = re.compile(r"(school|degree|discipline|start-month|start-year|end-month|end-year)--([0-9]+)")
# What the page adds to show a person is applying: its own check, not an answer.
CHECKS = ("g-recaptcha-enterprise-token", "cf-turnstile-response", "captcha_retried")
ATTACHMENT = re.compile(r"resume|cover_letter|question_[0-9]+")
QUESTION = re.compile(r"question_([0-9]+)(?:\[\])?")


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    document = dict(items)
    if len(document) != len(items):
        raise ValueError("Duplicate JSON keys.")
    return document


def _json(data: bytes) -> dict[str, Any]:
    if len(data) > MAX_PAYLOAD:
        raise ValueError("Oversized Greenhouse body.")
    result = json.loads(data, object_pairs_hook=_pairs)
    if not isinstance(result, dict):
        raise ValueError("Expected a JSON object.")
    return result


def _same_json(a: Any, b: Any) -> bool:
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def _filled(value: Any) -> Any:
    """The parts that say something: the page also sends empty sections and unanswered questions."""
    if isinstance(value, dict):
        kept = {key: _filled(item) for key, item in value.items() if not (key == "current" and item is False)}
        return {key: item for key, item in kept.items() if item not in (None, "", [], {})}
    if isinstance(value, list):
        return [item for item in map(_filled, value) if item not in (None, "", [], {})]
    return value


def words(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


def same_place(answer: str, shown: str) -> bool:
    """Whether a listed place ("Los Angeles, California, United States") is the one an answer names."""
    known = {**STATES, **dict.fromkeys(("us", "usa", "u s", "u s a"), "united states")}
    city, *rest = [words(part) for part in answer.split(",")]
    first, *wider = [words(part) for part in shown.split(",")]
    places = {known.get(part, part) for part in wider}
    return bool(city) and city == first and all(known.get(part, part) in places for part in rest)


def same_phone(a: str, b: str) -> bool:
    """The same number, however the site spaces it or shows its country code."""
    short, long = sorted((re.sub(r"\D", "", a), re.sub(r"\D", "", b)), key=len)
    return short == long or len(short) >= 10 and len(long) - len(short) <= 3 and long.endswith(short)


def _place_name(place: dict[str, Any]) -> str:
    """A city as Greenhouse's page writes it: city, state, country."""
    parts = [part.strip() for part in place["label"].split(",")]
    if not 2 <= len(parts) <= 3:
        return str(place["label"])
    if len(parts) == 2:
        return f"{parts[0]}, {place['country']}"
    wide = place.get("macroregion")
    state = wide if parts[1] in {wide, place.get("macroregion_a")} else place.get("region")
    return f"{parts[0]}, {state or ''}, {place['country']}"


def target_for(saved: str) -> tuple[str, str, str, str] | None:
    match = greenhouse.posting(saved)
    origin = JOB_HOSTS.get(urlsplit(saved).hostname or "")
    if match is None or origin is None:
        return None
    return origin, *match, f"/{match[0]}/jobs/{match[1]}"


def storage_url(url: str) -> bool:
    parts = urlsplit(url)
    return (
        parts.scheme == "https"
        and parts.hostname in STORAGE_HOSTS
        and parts.port in {None, 443}
        and parts.username is None
        and parts.path in {"", "/"}
        and not parts.query
        and not parts.fragment
    )


@dataclass
class Hosted:
    saved: str
    origin: str
    board: str
    job: str
    path: str
    questions: dict[str, dict[str, Any]] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)
    upload_url: str = ""
    presign: dict[str, Any] = field(default_factory=dict)
    uploaded: dict[str, tuple[str, str, str]] = field(default_factory=dict)
    configured: bool = False
    # The confirmed answers a school or degree list may be searched for, once the student confirmed them.
    lookups: set[str] = field(default_factory=set)
    # Whether the student is filling the form, who may look up anything.
    by_hand: Callable[[], bool] = lambda: False
    # The IDs the board's own lists gave for each school, degree and discipline.
    listed: dict[str, dict[str, set[str]]] = field(default_factory=dict)
    # The cities the page's own search gave, best match first: other names for each, and where it is.
    names: dict[str, tuple[str, set[str]]] = field(default_factory=dict)
    spots: dict[str, set[tuple[float, float, str]]] = field(default_factory=dict)

    @classmethod
    def for_page(cls, saved: str) -> Hosted | None:
        config = target_for(saved)
        return cls(saved, *config) if config else None

    @property
    def destination(self) -> str:
        return self.origin + self.path

    @property
    def presign_url(self) -> str:
        return self.origin + "/uncacheable_attributes/presigned_fields"

    def _presign_names(self, url: str) -> set[str]:
        parts = urlsplit(url)
        if not _matches(self.presign_url, urljoin(url, parts.path)):
            return set()
        pairs = parse_qs(parts.query, strict_parsing=True, max_num_fields=100)
        if set(pairs) != {"fields[]"}:
            return set()
        return set(pairs["fields[]"])

    def _looks_up(self, url: str) -> bool:
        """A search of the board's own school, degree or discipline list for a confirmed answer."""
        parts = urlsplit(url)
        lists = {f"{self.origin}/v1/boards/{self.board}/education/{name}" for name in EDUCATION}
        if not any(_matches(item, urljoin(url, parts.path)) for item in lists):
            return False
        query = parse_qs(parts.query, strict_parsing=bool(parts.query), max_num_fields=10)
        term = query.pop("term", [""])[0].casefold()
        page = query.pop("page", ["1"])[0]
        return (
            not query
            and page.isdecimal()
            and (self.by_hand() or any(term in answer for answer in self.lookups | {""}))
        )

    def _finds_place(self, url: str) -> bool:
        """A search of the page's city list for a confirmed answer."""
        parts = urlsplit(url)
        if not _matches(PLACES, urljoin(url, parts.path)):
            return False
        query = parse_qs(parts.query, max_num_fields=10)
        text = query.pop("text", [""])[0].strip().casefold()
        return (
            bool(text)
            and set(query) <= {"api_key", "layers", "lang", "size"}
            and (self.by_hand() or any(text in answer for answer in self.lookups))
        )

    def place(self, answer: str) -> str:
        """The listed city an answer such as "Los Angeles, CA" means, or nothing."""
        city, *rest = [words(part) for part in answer.split(",")]
        for shown, (name, others) in self.names.items():
            if words(shown) == words(answer) or name == city and all(part in others for part in rest):
                return shown
        return ""

    def permitted_read(self, request: Request) -> bool:
        if request.method != "GET" or not self.configured:
            return False
        if self._looks_up(request.url) or self._finds_place(request.url):
            return True
        names = self._presign_names(request.url)
        return bool(names) and all(self.questions.get(name, {}).get("type") == "input_file" for name in names)

    def read_response(self, request: Request, reply: APIResponse) -> None:
        if reply.status != 200:
            return
        if _matches(request.url, self.saved):
            try:
                marker = "window.__remixContext = "
                html = reply.text()
                data, _ = json.JSONDecoder(object_pairs_hook=_pairs).raw_decode(html.split(marker, 1)[1])
                loaders = data["state"]["loaderData"]
                route = loaders["routes/$url_token_.jobs_.$job_post_id"]
                job = route["jobPost"]
                if (
                    str(route["jobPostId"]) != self.job
                    or route["urlToken"] != self.board
                    or route["submitPath"] != self.destination
                    or loaders["root"]["ENV"]["JBEN_URL"] != self.origin
                    or route["confirmationPath"] != self.path + "/confirmation"
                ):
                    return
                fingerprint = job["fingerprint"]
                if not isinstance(fingerprint, str) or not re.fullmatch(r"[a-f0-9]{40}", fingerprint):
                    return
                self.metadata = {"fingerprint": fingerprint}
                csrf = route.get("csrfToken")
                if csrf is not None:
                    if not re.fullmatch(r"(?:authenticity_token|csrf_token)", csrf["key"]):
                        return
                    self.metadata[csrf["key"]] = csrf["value"]
                self.questions = {
                    question["fields"][0]["name"]: question["fields"][0] for question in job["questions"]
                }
            except IndexError, KeyError, TypeError, ValueError:
                return
            self.configured = True
        elif self._finds_place(request.url):
            with suppress(ValueError, KeyError, TypeError):
                for item in json.loads(reply.body())["features"]:
                    place, (longitude, latitude) = item["properties"], item["geometry"]["coordinates"]
                    shown = _place_name(place)
                    others = {words(str(place[key])) for key in PLACE_NAMES if place.get(key)}
                    self.names.setdefault(shown, (words(shown.split(",")[0]), others))
                    self.spots.setdefault(shown, set()).add(
                        (float(latitude), float(longitude), place.get("country_code") or "")
                    )
        elif self._looks_up(request.url):
            kind = urlsplit(request.url).path.rsplit("/", 1)[1].removesuffix("s")
            with suppress(ValueError, KeyError, TypeError):
                for item in json.loads(reply.body())["items"]:
                    self.listed.setdefault(kind, {}).setdefault(words(item["text"]), set()).add(
                        str(item["id"])
                    )
        elif self.permitted_read(request):
            data = _json(reply.body())
            names = self._presign_names(request.url)
            url = data.pop("url", "")
            if isinstance(url, str) and storage_url(url) and set(data) == names:
                self.upload_url = url
                self.presign = data

    def check_upload(self, request: Request, name: str, filename: str, sha: str) -> str:
        if not self.upload_url or not _matches(self.upload_url, request.url) or name not in self.presign:
            raise WorkspaceStateError("The Greenhouse upload destination was not approved for this field.")
        data = request_payload(request)
        policy = self.presign[name]
        if data[file_entry("file", filename, sha)] != 1:
            raise WorkspaceStateError("The Greenhouse upload file or SHA-256 differs from the package.")
        keys = [value for key, kind, value, _ in data if key == "key" and kind == "text"]
        template = policy["key"]
        expected = [
            text_entry("utf8", "✓"),
            text_entry("authenticity_token", "1234"),
            text_entry("Content-Type", "application/octet-stream"),
            file_entry("file", filename, sha),
            *(text_entry(key, value) for key, value in policy["fields"].items()),
        ]
        if (
            len(keys) != 1
            or template.count("{timestamp}") != 1
            or template.count("{unique_id}") != 1
            or not re.fullmatch(
                re.escape(template)
                .replace(r"\{timestamp\}", "[0-9]{13}")
                .replace(r"\{unique_id\}", "[a-z0-9]{1,14}"),
                keys[0],
            )
        ):
            raise WorkspaceStateError("The Greenhouse upload key does not match the approved field.")
        for entry in [*expected, text_entry("key", keys[0])]:
            data[entry] -= 1
        if any(data.values()):
            raise WorkspaceStateError("The Greenhouse upload contained unexpected or altered data.")
        return self.upload_url.rstrip("/") + "/" + keys[0]

    def _educations(self, values: dict[str, Any]) -> list[dict[str, Any]]:
        rows: dict[int, dict[str, Any]] = {}
        for name, value in values.items():
            if (match := SCHOOLING.fullmatch(name)) is None:
                continue
            row, part = rows.setdefault(int(match[2]), {}), match[1]
            if not value:
                continue
            if part in {"school", "degree", "discipline"}:
                found = {value} if value.isdecimal() else self.listed.get(part, {}).get(words(value), set())
                if len(found) != 1:
                    raise WorkspaceStateError(f"The site's own entry for {value!r} could not be verified.")
                row["school_name_id" if part == "school" else f"{part}_id"] = next(iter(found))
            else:
                when, unit = part.split("-")
                if unit == "month":
                    if value.casefold() not in MONTHS:
                        raise WorkspaceStateError(f"The month {value!r} could not be read.")
                    value = MONTHS.index(value.casefold()) + 1
                row.setdefault(f"{when}_date", {})[unit] = value
        return [rows[index] for index in sorted(rows)]

    def expected(self, values: dict[str, Any], timezone: str) -> dict[str, Any]:
        approved: dict[str, Any] = {
            "first_name": "",
            "last_name": "",
            "email": "",
            "answers_attributes": {},
            "demographic_answers": [],
            "data_compliance": {},
            "attachments": {},
            "from_job_board_renderer": True,
            "employments": [],
            "time_zone": timezone,
        }
        query = parse_qs(urlsplit(self.saved).query)
        approved["mapped_url_token"] = next(iter(query.get("t") or query.get("gh_src") or ()), None)
        approved["appcast_click_id"] = next(iter(query.get("ccuid", ())), None)
        approved.update((key, values[key]) for key in BASIC if values.get(key))
        approved["educations"] = self._educations(values)
        if city := values.get(LOCATION):
            approved["location"] = self.place(city)
            if not approved["location"]:
                raise WorkspaceStateError(f"The site's own entry for {city!r} could not be verified.")
        for key, value in values.items():
            if (
                key not in BASIC
                and key not in self.questions
                and key not in {"country", LOCATION}
                and not SCHOOLING.fullmatch(key)
                and not key.startswith("gdpr_")
                and value not in (None, "", False, [])
            ):
                raise WorkspaceStateError(f"The Greenhouse request format for field {key!r} is unsupported.")
            if key.startswith("gdpr_") and isinstance(value, bool):
                approved["data_compliance"][key] = value
        answers = approved["answers_attributes"]
        for name, definition in self.questions.items():
            value = values.get(name)
            kind = definition["type"]
            question = QUESTION.fullmatch(name)
            if kind == "input_file":
                if name in self.uploaded:
                    filename, _sha, url = self.uploaded[name]
                    target = approved["attachments"] if question else approved
                    prefix = question[1] if question else name
                    target[prefix + "_url"] = url
                    target[prefix + "_url_filename"] = filename
            elif question:
                answer: dict[str, Any] = {"question_id": question[1], "priority": len(answers)}
                if kind in {"input_text", "textarea"}:
                    if value:
                        answer["text_value"] = value
                elif kind in {"multi_value_single_select", "multi_value_multi_select"}:
                    if isinstance(value, str) and value in {"0", "1"}:
                        answer["boolean_value"] = int(value)
                    else:
                        options = value if isinstance(value, list) else [value] if value else []
                        answer["answer_selected_options_attributes"] = {
                            str(index): {"question_option_id": option} for index, option in enumerate(options)
                        }
                else:
                    raise WorkspaceStateError(f"The Greenhouse question format for {name!r} is unsupported.")
                answers[question[1]] = answer
            elif value and name not in BASIC:
                raise WorkspaceStateError(f"The Greenhouse request format for field {name!r} is unsupported.")
        return {**self.metadata, "job_application": approved}

    def check_submission(self, request: Request, expected: dict[str, Any]) -> None:
        if not _matches(self.destination, request.url):
            raise WorkspaceStateError("The Greenhouse submission destination differs from the saved job.")
        content_type = request.headers.get("content-type", "").split(";", 1)[0].lower()
        if content_type != "application/json":
            raise WorkspaceStateError("The Greenhouse submission did not contain the expected JSON body.")
        data = _json(request.post_data_buffer or b"")
        for name in CHECKS:
            data.pop(name, None)
        data, expected = _filled(data), _filled(expected)
        sent, phone = data.get("job_application"), expected["job_application"].get("phone")
        if isinstance(sent, dict) and phone and same_phone(str(sent.get("phone") or ""), phone):
            sent["phone"] = phone
        if isinstance(sent, dict) and (city := expected["job_application"].get("location")):
            latitude, longitude, country = (str(sent.pop(key, "")) for key in SPOT)
            try:
                found = (float(latitude), float(longitude), country) in self.spots[city]
            except ValueError:
                found = False
            if not found:
                raise WorkspaceStateError("The city the page sends is not the one in the confirmed package.")
        if not _same_json(data, expected):
            actual = data.get("job_application")
            approved = expected["job_application"]
            differences = (
                sorted(key for key in approved if not _same_json(approved[key], actual.get(key)))
                if isinstance(actual, dict)
                else []
            )
            fields = ", ".join(key for key in differences if key in approved)
            hint = f" Review these sections: {fields}." if fields else ""
            raise WorkspaceStateError("The Greenhouse JSON differs from the confirmed package." + hint)

    def is_submission(self, request: Request) -> bool:
        return (
            _matches(self.destination, request.url)
            or b'"job_application"' in (request.post_data_buffer or b"")[:MAX_PAYLOAD]
        )

    def confirmation(self, url: str) -> bool:
        parts = urlsplit(url)
        if not _matches(urljoin(self.saved, self.path + "/confirmation"), urljoin(url, parts.path)):
            return False
        return not parts.query or bool(re.fullmatch(r"v=[0-9a-f]{4}", parts.query))
