"""Personal details use the normal student-only routes and native Windows protection."""

from __future__ import annotations

import base64
import json
import zipfile

import pytest
import typst
from fastapi.testclient import TestClient

from student_workspace import context, personal_details, recovery, search
from student_workspace.agent.privacy import clean_text
from student_workspace.state import STATE_DIR, WorkspaceStateError
from student_workspace.web.app import create_app
from student_workspace.web.security import CSRF_HEADER
from student_workspace.workspace import initialize_workspace

ORIGIN = "http://127.0.0.1:8767"
HEADERS = {"origin": ORIGIN, CSRF_HEADER: "1"}
API = "/api/personal-details"
ADDRESS = "47 Fictional Compass Terrace\nExample City"
EMAIL = "synthetic-field-address@example.invalid"


@pytest.fixture
def app(tmp_path):
    root = tmp_path / "workspace"
    initialize_workspace(root)
    with TestClient(create_app(root, "synthetic-session", port=8767), base_url=ORIGIN) as browser:
        assert (
            browser.get("/api/session/start?token=synthetic-session", follow_redirects=False).status_code
            == 303
        )
        yield root, browser


def post(browser, path, *, status=200, **body):
    response = browser.post(API + path, json=body, headers=HEADERS)
    assert response.status_code == status, response.text
    return response.json()


def test_details_are_session_protected_encrypted_and_kept_out_of_search_and_context(app, tmp_path):
    root, browser = app
    with TestClient(create_app(root, "synthetic-session", port=8767), base_url=ORIGIN) as unsigned:
        assert unsigned.get(API).status_code == 401
    assert browser.post(API + "/home_address", json={}).status_code == 403
    first = post(browser, "/home_address", revision=None, value=ADDRESS, may_include=False)
    saved = post(browser, "/email", revision=first["revision"], value=EMAIL, may_include=True)
    stale = post(browser, "/email", status=400, revision=first["revision"], value=EMAIL, may_include=False)
    assert "another window" in stale["detail"]

    path = root / STATE_DIR / "student-workspace" / "personal-details.bin"
    encrypted = path.read_bytes()
    assert ADDRESS.encode() not in encrypted and EMAIL.encode() not in encrypted
    assert personal_details.load(root).authorized() == {"email": EMAIL}
    asked = browser.get(API).json()
    assert asked == saved
    assert {item["id"] for item in asked["fields"]} == personal_details.FIELDS.keys()

    index, _ = search.open_index(root)
    try:
        indexed = "\n".join(str(row) for row in index.iterdump())
        assert ADDRESS not in indexed and EMAIL not in indexed and path.name not in indexed
    finally:
        index.close()
    overview = json.dumps(context.overview(root))
    assert "Fictional Compass" not in overview and EMAIL not in overview
    destination = tmp_path / "backup.zip"
    recovery.backup_workspace(root, destination, kind="state")
    with zipfile.ZipFile(destination) as backup:
        assert backup.read(path.relative_to(root).as_posix()) == encrypted

    cleared = post(browser, "/email", revision=saved["revision"], value=None, may_include=False)
    assert cleared["revision"] != saved["revision"]
    assert personal_details.load(root).authorized() == {}


def test_recovery_requires_explicit_reentry_when_windows_cannot_decrypt(app):
    root, browser = app
    valid = post(browser, "/email", revision=None, value=EMAIL, may_include=False)
    vault = root / STATE_DIR / "student-workspace" / "personal-details.bin"
    vault.write_bytes(b"An encrypted envelope that this Windows account cannot decrypt.")
    unreadable = browser.get(API).json()
    assert unreadable["revision"] != valid["revision"] and "Re-enter" in unreadable["error"]
    refused = post(
        browser, "/email", status=400, revision=unreadable["revision"], value=EMAIL, may_include=False
    )
    assert "Re-enter" in refused["detail"] and not personal_details.load(root).values
    with pytest.raises(WorkspaceStateError, match="Re-enter"):
        personal_details.load(root).authorized()
    recovered = post(
        browser,
        "/email",
        revision=unreadable["revision"],
        value=EMAIL,
        may_include=False,
        replace_unreadable=True,
    )
    assert recovered["error"] is None and not personal_details.load(root).authorized()


def test_sensitive_patterns_are_reported_locally_without_echoing_values(app):
    root, browser = app
    # Synthetic, publicly documented test numbers. No account or student data.
    numbers = ["123-45-6789", "4111 1111 1111 1111", "021000021"]
    result = post(browser, "/inspect", text="\n".join(numbers))
    assert {item["kind"] for item in result["findings"]} == {"national_id", "card_number", "routing_number"}
    body = json.dumps(result)
    assert all(number not in body for number in numbers)
    refusal = post(browser, "/ssn", status=400, revision=None, value=numbers[0], may_include=True)
    assert numbers[0] not in json.dumps(refusal)
    refusal = post(browser, "/home_address", status=400, revision=None, value=numbers[1], may_include=True)
    assert "Payment card number pattern" in refusal["detail"]
    assert numbers[1] not in json.dumps(refusal)
    assert not personal_details.load(root).values


def test_transcript_bytes_are_encrypted_and_not_returned_to_the_browser(app):
    root, browser = app
    content = typst.compile(b"Synthetic transcript")
    encoded = base64.b64encode(content).decode()
    stored = post(browser, "/transcript", revision=None, value=encoded, may_include=False)
    transcript = next(item for item in stored["fields"] if item["id"] == "transcript")
    assert transcript["present"] and transcript["value"] == ""
    assert encoded not in json.dumps(stored)
    assert personal_details.load(root).authorized() == {}
    opted = post(browser, "/transcript", revision=stored["revision"], may_include=True)
    assert opted["revision"] != stored["revision"]
    assert personal_details.load(root).authorized() == {"transcript": encoded}


def test_model_text_keeps_job_ids_in_links_but_not_phone_numbers():
    # A Greenhouse job ID has ten digits, like a phone number. Synthetic values only.
    link = "https://careers.acme.example/jobs?gh_jid=4567890123"
    cleaned = clean_text(f"Apply at {link} or call 456-789-0123 or (456) 789 0123.")
    assert link in cleaned and cleaned.count("{{phone}}") == 2
    assert (
        clean_text("https://acme.example/apply?ref=someone@example.com")
        == "https://acme.example/apply?ref={{email}}"
    )
    assert (
        clean_text("Card 4111 1111 1111 1111 in https://acme.example/?n=4111111111111111").count(
            "{{card_number}}"
        )
        == 2
    )


def test_model_text_keeps_record_ids_whose_digits_look_like_a_phone_number():
    # Résumé and evidence IDs are random hex; some hold a ten-digit run.
    ids = "sec_1135237978b3 bul_ab4567890123 ent_4567890123ab"
    assert clean_text(ids) == ids
    assert clean_text("Call 4567890123 or +1 456.789.0123.") == "Call {{phone}} or {{phone}}."


@pytest.mark.parametrize(
    "line",
    [
        "Citizenship: SECRET",
        "- Citizenship: SECRET",
        "* Date of birth: SECRET",
        "1. Home address: SECRET",
        "> Phone: SECRET",
        "## Visa status: SECRET",
        "- [x] Work authorization: SECRET",
        "**Citizenship:** SECRET",
        "- **Student ID**: SECRET",
        "- `GPA` (unweighted): SECRET",
        "| Citizenship | SECRET |",
        "| **Disability** | SECRET |",
    ],
)
def test_a_labeled_private_value_is_hidden_however_the_notes_are_written(line):
    cleaned = clean_text(f"Before\n{line}\nAfter")
    assert "SECRET" not in cleaned and "{{private_value}}" in cleaned
    assert cleaned.startswith("Before\n") and cleaned.endswith("\nAfter")
    assert clean_text(cleaned) == cleaned


@pytest.mark.parametrize(
    "text",
    [
        "GPA of 3.72",
        "GPA is 3.72",
        "a **GPA** 3.72",
        "a **GPA** (major): 3.72",
        "3.72/4.0 GPA",
        "3.72 cumulative GPA",
    ],
)
def test_a_gpa_in_a_sentence_is_hidden(text):
    cleaned = clean_text(f"Graduated with {text}.")
    assert "3.72" not in cleaned and "{{gpa}}" in cleaned


@pytest.mark.parametrize(
    "text",
    [
        "- Built a health app: 3 releases",
        "- Healthy habits: walking",
        "Phone screens are 30 minutes",
        "| GPA | Citizenship |".replace("GPA | Citizenship", "Term | Course"),
        "Addressed 4 bugs: all fixed",
        "- Medical devices team, 12 people",
        "| Citizenship |",
    ],
)
def test_ordinary_text_is_left_alone(text):
    assert clean_text(text) == text


def test_no_ai_run_starts_while_the_saved_details_cannot_be_opened(tmp_path):
    from student_workspace.agent import runs

    root = tmp_path / "workspace"
    initialize_workspace(root)

    personal_details.save(root, "citizenship", {"revision": None, "value": "Freedonia", "may_include": False})
    personal_details._path(root).write_bytes(b"sealed on another computer")
    before = set(runs.ACTIVE)
    with pytest.raises(WorkspaceStateError, match="Re-enter"):
        runs.Run(root, "assistant", "api_key", "model")
    assert before == runs.ACTIVE
    personal_details._path(root).unlink()
    runs.Run(root, "assistant", "api_key", "model").finish()


def test_a_damaged_ai_run_is_listed_and_does_not_hide_the_others(tmp_path):
    from student_workspace.agent import runs

    root = tmp_path / "workspace"
    initialize_workspace(root)

    good = runs.Run(root, "assistant", "api_key", "model")
    good.finish()
    for number, content in enumerate(("{", "{}", '{"id": "x"}')):
        runs._run_path(root, f"airun_{number:016x}").write_text(content, encoding="utf-8")
    listed = {row["id"]: row["status"] for row in runs.recent(root)}
    assert listed.pop(good.data["id"]) == "completed"
    assert set(listed.values()) == {"unreadable"} and len(listed) == 3


# ---------- saved details answer forms without being asked for again ----------


def _question(label, options=(), role=""):
    return {
        "label": label,
        "question": label,
        "kind": "text",
        "role": role,
        "options": [{"label": text, "value": text, "disabled": False} for text in options],
        "multiple": False,
    }


@pytest.mark.parametrize(
    "key, value, label, options, expected",
    [
        (
            "work_authorization",
            "ANY_EMPLOYER",
            "Are you authorized to work in the U.S.?",
            ("Yes", "No"),
            "Yes",
        ),
        ("work_authorization", "NOT_AUTHORIZED", "Are you legally authorized to work?", ("Yes", "No"), "No"),
        (
            "sponsorship",
            "NEVER_SPONSORED",
            "Will you now or in the future require sponsorship?",
            ("Yes", "No"),
            "No",
        ),
        (
            "sponsorship",
            "SPONSORED_LATER",
            "Will you now or in the future require sponsorship?",
            ("Yes", "No"),
            "Yes",
        ),
        # A program named as an example changes nothing about needing a sponsor.
        (
            "sponsorship",
            "NEVER_SPONSORED",
            "Will you require sponsorship for employment now or in the future (e.g, H1B visa)?",
            ("Yes", "No"),
            "No",
        ),
        (
            "sponsorship",
            "SPONSORED_LATER",
            "Will you now or in the future require sponsorship for employment visa status (e.g. H-1B)?",
            ("Yes", "No"),
            "Yes",
        ),
        # Not certain, so the student answers.
        (
            "sponsorship",
            "SPONSORED_LATER",
            "Will you require sponsorship in the future, including OPT or CPT?",
            ("Yes", "No"),
            None,
        ),
        ("sponsorship", "NEVER_SPONSORED", "Are you on an H-1B visa?", ("Yes", "No"), None),
        ("sponsorship", "SPONSORED_LATER", "Do you require sponsorship?", ("Yes", "No"), None),
        ("sponsorship", "NEVER_SPONSORED", "Can you work without sponsorship?", ("Yes", "No"), None),
        (
            "work_authorization",
            "WITH_VISA",
            "Work authorization under CPT is limited. Are you authorized?",
            ("Yes", "No"),
            None,
        ),
        ("work_authorization", "ANY_EMPLOYER", "Work authorization", ("Citizen", "Visa"), None),
    ],
)
def test_a_saved_work_status_answers_only_plain_questions(key, value, label, options, expected):
    from student_workspace import drafting

    field = _question(label, options)
    assert drafting.private_answer(field, key, getattr(personal_details, value)) == expected


def test_a_saved_detail_in_the_students_words_goes_in_a_text_field():
    from student_workspace import drafting

    assert drafting.private_answer(_question("Phone"), "phone", "310 555 0100") == "310 555 0100"
    assert drafting.expand("{{phone}}", {"phone": "310 555 0100"}, _question("Phone")) == "310 555 0100"


@pytest.mark.parametrize(
    "label, options, expected",
    [
        ("GPA (Undergraduate)*", ("4.00", "3.90", "3.85"), "3.90"),
        ("GPA (Undergraduate)*", ("3.5 or above", "Below 3.5"), None),
        ("GPA (Graduate)*", ("4.00", "3.90"), None),
        ("GPA (Doctorate)", (), None),
        ("High school GPA", (), None),
        ("Cumulative GPA", (), "3.9"),
    ],
)
def test_the_saved_gpa_answers_only_its_own_program(label, options, expected):
    from student_workspace import drafting

    assert drafting.private_answer(_question(label, options), "gpa", "3.9") == expected


@pytest.mark.parametrize(
    ("label", "address", "fits"),
    [
        ("Address (include city, state, and zip code)", "12 Example Dr", False),
        ("Address (include city, state, and zip code)", "12345 Example Dr", False),
        ("Address (include city, state, and zip code)", "12 Example Dr, Springfield, IL 62701", True),
        ("Street address", "12 Example Dr", True),
    ],
)
def test_a_street_alone_does_not_answer_a_full_address(label, address, fits):
    from student_workspace import drafting

    answer = drafting.private_answer(_question(label), "home_address", address)
    assert answer == (address if fits else None)
