"""Manual Outreach through the app, with only synthetic private workspaces."""

import json
import os
import zipfile
from datetime import date
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
from student_workspace.applications import set_status
from student_workspace.migration import MigrationNeeded, pending_migrations, require_current_data
from student_workspace.state import STATE_DIR, WorkspaceStateError
from student_workspace.web.serve import prepare_launch

from opportunity_discovery import outreach, workspace_data
from opportunity_discovery.outreach import load
from opportunity_discovery.tool_setup import check_workspace
from tests.section import PREFIX, Section, register
from tests.test_review import make_workspace
from tests.test_web import PROMOTED, board  # noqa: F401 - shared synthetic board fixture

OUTREACH = f"{STATE_DIR}/opportunity-discovery/outreach.json"


def test_manual_company_contacts_draft_and_history(request):
    root, app = request.getfixturevalue("board")
    assert app.get("/outreach")["companies"] == []
    assert not (root / OUTREACH).exists()
    assert app.client.post(PREFIX + "/outreach", json={"name": "Blocked"}).status_code == 403
    app.post("/outreach", {"name": "Example Labs", "website": "file:///invalid"}, status=422)
    company = app.post(
        "/outreach", {"name": " Example Labs ", "website": "https://example.invalid", "location": "Pasadena"}
    )
    path = f"/outreach/{company['id']}"
    assert company["name"] == "Example Labs" and company["status"] == "not-contacted"
    app.post(f"{path}/contacts", {"name": "Sam Example", "email": "sam@example.invalid?bcc=x"}, status=422)
    company = app.post(
        f"{path}/contacts",
        {
            "name": "Sam Example",
            "role": "Engineer",
            "email": "sam+test@example.invalid",
            "source": "Synthetic networking event",
        },
    )
    contact_id = company["contacts"][0]["id"]
    app.post(f"{path}/contacts", {"name": "Jo Example"})  # An email address is optional.
    draft = {"subject": "Internship check-in & next steps", "body": "Hi Sam,\n\nIs spring a good time?"}
    saved = app.post(f"{path}/contacts/{contact_id}/draft", draft)
    assert saved["contacts"][0]["draft"] == draft and saved["history"] == []
    assert saved["status"] == "not-contacted" and saved["follow_up_on"] is None
    app.post(f"{path}/contacts/{contact_id}/draft", {**draft, "subject": "Hi\r\nBcc: example"}, status=422)
    edited = app.post(f"{path}/contacts/{contact_id}", {"name": "Sam Example", "role": "Lead Engineer"})
    assert edited["contacts"][0]["draft"] == draft
    assert edited["contacts"][1]["name"] == "Jo Example"
    company = app.post(path, {"name": "Example Robotics", "location": "Los Angeles"})
    assert company["contacts"][0]["id"] == contact_id
    assert company["name"] == "Example Robotics"

    sent = {
        "contact_id": contact_id,
        "direction": "sent",
        "on": "2027-01-01",
        "subject": draft["subject"],
        "text": draft["body"],
    }
    app.post(f"{path}/history", {**sent, "on": "2027-02-31"}, status=422)
    app.post(f"{path}/history", {**sent, "contact_id": company["id"]}, status=400)
    company = app.post(f"{path}/history", sent)
    assert (company["status"], company["follow_up_on"]) == ("waiting", "2027-01-15")
    reply = app.post(
        f"{path}/history",
        {
            "contact_id": contact_id,
            "direction": "received",
            "on": "2027-01-03",
            "outcome": "Check again in spring",
            "follow_up_on": "2027-04-01",
        },
    )
    assert (reply["status"], reply["follow_up_on"]) == ("replied", "2027-04-01")
    assert [item["direction"] for item in reply["history"]] == ["sent", "received"]
    update = {"status": "check-back-later", "follow_up_on": "2027-04-05"}
    company = app.post(f"{path}/follow-up", update)
    assert all(company[key] == value for key, value in update.items())
    assert app.get(path) == company
    assert app.get("/outreach")["companies"][0]["status"] == "check-back-later"
    assert check_workspace(root)[0] == 0


def test_links_use_owner_ids_and_keep_missing_records_visible(request):
    root, app = request.getfixturevalue("board")
    application = app.post("", {"opportunity_id": PROMOTED}, prefix="/api/applications")
    identifier = application["application_id"]
    company = app.post("/outreach", {"name": "Example Labs"})
    path = f"/outreach/{company['id']}"
    before = (root / application["path"] / "application.json").read_bytes()
    board_before = (root / STATE_DIR / "board.json").read_bytes()
    assert (
        app.get("/outreach/link-options", kind="application", search="FIRMWARE")["items"][0]["id"]
        == identifier
    )
    assert PROMOTED in {
        item["id"]
        for item in app.get("/outreach/link-options", kind="opportunity", search="firmware")["items"]
    }
    opportunity_link = {"kind": "opportunity", "id": PROMOTED, "linked": True}
    application_link = {"kind": "application", "id": identifier, "linked": True}
    app.post(f"{path}/links", {**opportunity_link, "id": "opp_" + "0" * 32}, status=400)
    app.post(f"{path}/links", {**application_link, "id": application["path"]}, status=422)
    app.post(f"{path}/links", opportunity_link)
    app.post(f"{path}/links", opportunity_link)  # Retry is idempotent.
    company = app.post(f"{path}/links", application_link)
    assert [link["id"] for link in company["links"]] == [PROMOTED, identifier]
    assert all(link["label"] for link in company["links"])
    assert before == (root / application["path"] / "application.json").read_bytes()
    assert board_before == (root / STATE_DIR / "board.json").read_bytes()
    folder = root / application["path"]
    renamed = folder.rename(folder.with_name("renamed-synthetic-application"))
    renamed_link = app.get(path)["links"][1]
    assert renamed_link["id"] == identifier
    assert renamed.name in renamed_link["label"]
    (renamed / "application.json").rename(renamed / "application.json.saved")
    assert app.get(path)["links"][1] == {"kind": "application", "id": identifier, "label": None}
    assert len(app.post(f"{path}/links", {**application_link, "linked": False})["links"]) == 1


def test_company_writes_refuse_website_credentials_and_legacy_records_stay_readable(tmp_path):
    root = make_workspace(tmp_path)
    app = Section(root)
    url = "https://synthetic-user:synthetic-pass@example.invalid/path"
    for website in (url, "https://@example.invalid"):
        error = app.post("/outreach", {"name": "Example Labs", "website": website}, status=400)
        assert error == {"detail": "Remove credentials from the company website URL."}
    for website in (url + "a" * 500, url.replace("example.invalid", "[example.invalid")):
        assert app.post("/outreach", {"name": "Example Labs", "website": website}, status=422) == {
            "detail": "Enter a full HTTP(S) company website URL of at most 500 characters."
        }
    assert not (root / OUTREACH).exists()

    company = app.post("/outreach", {"name": "Example Labs", "website": "https://example.invalid"})
    path = f"/outreach/{company['id']}"
    saved = root / OUTREACH
    before = saved.read_bytes()
    assert app.post(path, {"name": "New Name", "website": url}, status=400) == error
    assert saved.read_bytes() == before

    legacy = json.loads(before)
    legacy["companies"][0]["website"] = url
    saved.write_text(json.dumps(legacy), encoding="utf-8")
    assert app.get("/outreach")["companies"][0]["id"] == company["id"]
    assert app.get(path)["website"] == url
    app.post(f"{path}/follow-up", {"status": "waiting"})
    assert (
        app.post(path, {"name": "Example Labs", "website": "https://example.invalid"})["website"]
        == "https://example.invalid"
    )


def test_message_api_rejects_prohibited_values_without_echo_or_write(tmp_path):
    root = make_workspace(tmp_path)
    app = Section(root)
    company = app.post("/outreach", {"name": "Example Labs"})
    path = f"/outreach/{company['id']}"
    company = app.post(f"{path}/contacts", {"name": "Sam Example"})
    contact_id = company["contacts"][0]["id"]
    draft_path = f"{path}/contacts/{contact_id}/draft"
    draft = {
        "subject": "Sandbox development",
        "body": "The API key is required for sandbox requests. The API key is case-sensitive.",
    }
    app.post(draft_path, draft)
    message_fields = {"contact_id": contact_id, "on": "2027-01-01", "direction": "sent"}
    app.post(f"{path}/history", {**message_fields, "text": "We discussed password reset and token rotation."})
    saved = root / OUTREACH
    before = saved.read_bytes()
    rejected = {"detail": "Remove credentials or other sensitive values from the message."}
    synthetic = "not-a-real-credential"
    for fields in (
        {"subject": f"Password: <{synthetic}>"},
        {"body": f"The API key is {synthetic}."},
        {"body": f"Authorization: Bearer {synthetic}"},
        {"body": f"Settings\r\nAPI\r\nkey:\r\n  {synthetic}"},
    ):
        assert app.post(draft_path, {**draft, **fields}, status=400) == rejected
        assert saved.read_bytes() == before
    for fields in (
        {"subject": f"Access token = {synthetic}"},
        {"text": "Synthetic ID pattern 000-00-0000"},
        {"outcome": f"Password:\n{synthetic}"},
    ):
        assert app.post(f"{path}/history", {**message_fields, **fields}, status=400) == rejected
        assert saved.read_bytes() == before

    invalid = {"detail": "Check the message fields and their length and try again."}
    assert app.post(draft_path, f"Password: {synthetic}", status=422) == invalid
    assert app.post(draft_path, {"subject": f"Password:\r\n{synthetic}"}, status=422) == invalid
    oversized = {**message_fields, "outcome": f"Password: {synthetic}" * 500}
    assert app.post(f"{path}/history", oversized, status=422) == invalid
    assert app.post(f"{path}/history", {**message_fields, synthetic: synthetic}, status=422) == invalid
    assert saved.read_bytes() == before


def test_message_service_guards_writes_and_legacy_text_can_be_corrected(tmp_path):
    root = make_workspace(tmp_path)
    company = outreach.create_company(root, outreach.CompanyDetails(name="Example Labs"))
    company = outreach.update_contact(root, company.id, outreach.ContactFields(name="Sam Example"))
    contact_id = company.contacts[0].id
    company = outreach.record_message(
        root,
        company.id,
        outreach.MessageInput(contact_id=contact_id, on=date(2027, 1, 1), direction="sent", text="Check-in"),
    )
    message = company.history[0]
    saved = root / OUTREACH
    legacy = company.model_dump(mode="json")
    secret = "Password: <synthetic fixture>"
    legacy["contacts"][0]["draft"]["body"] = secret
    legacy["history"][0]["text"] = secret
    saved.write_text(json.dumps({"companies": [legacy]}), encoding="utf-8")
    before = saved.read_bytes()
    assert load(root).company(company.id).contact(contact_id).draft.body == secret
    assert load(root).company(company.id).history[0].text == secret

    invalid = outreach.Draft(body="The API key is testfixture.")
    with pytest.raises(WorkspaceStateError, match="^Remove credentials or other sensitive values"):
        outreach.save_draft(root, company.id, contact_id, invalid)
    assert saved.read_bytes() == before
    invalid_message = outreach.MessageInput(
        contact_id=contact_id, on=date(2027, 1, 2), direction="received", outcome="Password:\n  synthetic"
    )
    with pytest.raises(WorkspaceStateError, match="^Remove credentials or other sensitive values"):
        outreach.record_message(root, company.id, invalid_message)
    assert saved.read_bytes() == before

    app = Section(root)
    path = f"/outreach/{company.id}"
    assert app.get(path)["history"][0]["text"] == secret
    correction_path = f"{path}/history/{message.id}"
    app.post(correction_path, {"text": secret}, status=400)
    assert saved.read_bytes() == before
    app.post(correction_path, {"contact_id": str(contact_id), "text": secret}, status=422)
    assert saved.read_bytes() == before
    draft = outreach.Draft(subject="Password reset", body="The password is never shared.")
    outreach.save_draft(root, company.id, contact_id, draft)
    updated = app.post(correction_path, {})
    assert updated["history"] == [{**message.model_dump(mode="json"), "text": ""}]
    assert updated["status"] == company.status and updated["follow_up_on"] == "2027-01-15"
    assert load(root).company(company.id).contact(contact_id).draft == draft


def test_older_history_keeps_current_follow_up_and_rejects_an_explicit_date(tmp_path):
    root = make_workspace(tmp_path)
    app = Section(root)
    company = app.post("/outreach", {"name": "Example Labs"})
    path = f"/outreach/{company['id']}"
    company = app.post(f"{path}/contacts", {"name": "Sam Example"})
    message = {"contact_id": company["contacts"][0]["id"], "text": "Synthetic correspondence"}
    current = app.post(
        f"{path}/history",
        {**message, "direction": "received", "on": "2026-12-10", "follow_up_on": "2027-01-30"},
    )
    older = {**message, "direction": "sent", "on": "2026-11-01"}
    assert (
        "Clear its follow-up date"
        in app.post(f"{path}/history", {**older, "follow_up_on": "2027-01-01"}, status=400)["detail"]
    )
    assert app.get(path) == current
    backfilled = app.post(f"{path}/history", older)
    assert (backfilled["status"], backfilled["follow_up_on"]) == ("replied", "2027-01-30")
    app.post(f"{path}/follow-up", {"status": "check-back-later", "follow_up_on": "2027-02-01"})
    backfilled = app.post(f"{path}/history", {**older, "on": "2026-11-15", "direction": "received"})
    assert (backfilled["status"], backfilled["follow_up_on"]) == ("check-back-later", "2027-02-01")
    assert [row["on"] for row in backfilled["history"]] == ["2026-12-10", "2026-11-01", "2026-11-15"]
    same_day = app.post(f"{path}/history", {**older, "on": "2026-12-10"})
    assert (same_day["status"], same_day["follow_up_on"]) == ("waiting", "2026-12-24")


def test_picker_and_links_disambiguate_same_title_owner_records(request):
    root, app = request.getfixturevalue("board")
    first = app.post("", {"opportunity_id": PROMOTED}, prefix="/api/applications")
    set_status(root, first["application_id"], "rejected")
    second = app.post(
        "",
        {"opportunity_id": PROMOTED, "folder": "applications/second-synthetic"},
        prefix="/api/applications",
    )
    duplicate = "opp_" + "0" * 32
    board_path = root / STATE_DIR / "board.json"
    board_data = json.loads(board_path.read_bytes())
    item = board_data["opportunities"][PROMOTED]
    item["collector_snapshot"].update(location_text="Pasadena", provider_req_id="SYN-210")
    board_data["opportunities"][duplicate] = {
        **item,
        "opportunity_id": duplicate,
        "collector_snapshot": {**item["collector_snapshot"], "opportunity_id": duplicate},
    }
    board_path.write_text(json.dumps(board_data), encoding="utf-8")

    application_options = {
        row["id"]: row["label"]
        for row in app.get("/outreach/link-options", kind="application", search=first["title"])["items"]
    }
    assert "Rejected" in application_options[first["application_id"]]
    assert first["path"] in application_options[first["application_id"]]
    assert "In progress" in application_options[second["application_id"]]
    assert second["path"] in application_options[second["application_id"]]
    postings = {
        row["id"]: row["label"]
        for row in app.get("/outreach/link-options", kind="opportunity", search=first["title"])["items"]
    }
    assert all(metadata in postings[PROMOTED] for metadata in ("Pasadena", "Req SYN-210", PROMOTED))
    assert postings[duplicate].endswith(duplicate)
    assert postings[duplicate] != postings[PROMOTED]
    company = app.post("/outreach", {"name": "Example Labs"})
    path = f"/outreach/{company['id']}"
    app.post(f"{path}/links", {"kind": "opportunity", "id": duplicate, "linked": True})
    linked = app.post(
        f"{path}/links", {"kind": "application", "id": second["application_id"], "linked": True}
    )
    assert [(link["id"], link["label"]) for link in linked["links"]] == [
        (duplicate, postings[duplicate]),
        (second["application_id"], application_options[second["application_id"]]),
    ]


def test_opportunity_picker_searches_posting_details_before_pagination(request):
    root, app = request.getfixturevalue("board")
    board_path = root / STATE_DIR / "board.json"
    data = json.loads(board_path.read_bytes())
    records = data["opportunities"]
    template = records[PROMOTED]
    identifiers = [f"opp_{index:032x}" for index in range(1, 29)]
    for index, identifier in enumerate(identifiers):
        records[identifier] = {
            **template,
            "opportunity_id": identifier,
            "collector_snapshot": {
                **template["collector_snapshot"],
                "opportunity_id": identifier,
                "location_text": "Synthetic Valley" if index > 0 else "Example County",
                "provider_req_id": f"SYN-REQ-{index:03d}",
            },
        }
    board_path.write_text(json.dumps(data), encoding="utf-8")
    before = board_path.read_bytes()

    def options(search="", offset=0):
        return app.get("/outreach/link-options", kind="opportunity", search=search, offset=offset)

    assert identifiers[-1] not in [row["id"] for row in options()["items"]]
    exact = options("syn-req-027")
    assert exact["next_offset"] is None
    assert [row["id"] for row in exact["items"]] == identifiers[-1:]
    assert "Req SYN-REQ-027" in exact["items"][0]["label"]
    assert [row["id"] for row in options("syn-req-")["items"]] == identifiers[:25]
    assert [row["id"] for row in options("syn-req-", offset=25)["items"]] == identifiers[25:]
    location = options("  SYNTHETIC VALLEY  ")
    assert location["next_offset"] == 25
    assert [row["id"] for row in location["items"]] == identifiers[1:26]
    later = options("synthetic valley", offset=location["next_offset"])
    assert later["next_offset"] is None
    assert [row["id"] for row in later["items"]] == identifiers[26:]
    assert all("Synthetic Valley" in row["label"] for row in later["items"])
    for search in ("syn-req-", "Synthetic Valley"):
        assert app.get("/items", view="all", search=search)["items"] == []
    regular = app.get("/items", view="all", search=identifiers[-1])["items"]
    assert [row["opportunity_id"] for row in regular] == identifiers[-1:]
    assert {"provider_req_id", "location_text"}.isdisjoint(regular[0])
    assert board_path.read_bytes() == before


@pytest.mark.skipif(os.name != "nt", reason="Windows hands off through the OS association")
def test_native_draft_handoff_is_a_guarded_compose_request(tmp_path, monkeypatch):
    app = Section(make_workspace(tmp_path))
    assert app.get("/outreach")["native_mail_client"] is True
    company = app.post("/outreach", {"name": "Example Labs"})
    path = f"/outreach/{company['id']}"
    company = app.post(f"{path}/contacts", {"name": "Pat Example", "email": "pat+test@example.invalid"})
    open_path = f"{path}/contacts/{company['contacts'][0]['id']}/open-draft"
    invoked = []
    monkeypatch.setattr(os, "startfile", invoked.append)
    draft = {
        "subject": "Check-in & résumé?",
        "body": "Hello,\nWould spring work? &bcc=other",
        "recipient": "pat+test@example.invalid",
    }
    assert app.client.post(PREFIX + open_path, json=draft).status_code == 403
    app.post(open_path, {"subject": draft["subject"], "body": draft["body"]}, status=422)
    app.post(open_path, {**draft, "subject": "Hi\nBcc: other"}, status=422)
    contact_path = open_path.removesuffix("/open-draft")
    app.post(contact_path, {"name": "Pat Example", "email": ""})
    assert "Refresh the recipient" in app.post(open_path, draft, status=409)["detail"]
    company = app.post(contact_path, {"name": "Pat Example", "email": "updated+example@example.invalid"})
    assert "Refresh the recipient" in app.post(open_path, draft, status=409)["detail"]
    assert not invoked
    draft["recipient"] = company["contacts"][0]["email"]
    assert app.post(open_path, draft) == {"requested": True}
    uri = urlsplit(invoked[0])
    assert uri.scheme == "mailto" and unquote(uri.path) == draft["recipient"]
    assert parse_qs(uri.query) == {
        "subject": [draft["subject"]],
        "body": [draft["body"].replace("\n", "\r\n")],
    }
    assert app.get(path) == company  # Opening does not save a draft, history, or a follow-up.

    def no_client(_uri):
        raise OSError("no synthetic mail association")

    monkeypatch.setattr(os, "startfile", no_client)
    assert "Copy draft" in app.post(open_path, draft, status=400)["detail"]
    assert app.get(path) == company


def test_gmail_compose_checks_current_contact_and_never_records_or_echoes_draft(
    tmp_path, monkeypatch, caplog
):
    import webbrowser

    app = Section(make_workspace(tmp_path))
    company = app.post("/outreach", {"name": "Example Labs"})
    path = f"/outreach/{company['id']}"
    company = app.post(f"{path}/contacts", {"name": "Pat Example", "email": "pat+test@example.invalid"})
    contact_path = f"{path}/contacts/{company['contacts'][0]['id']}"
    compose = f"{contact_path}/open-draft"
    draft = {
        "subject": "Check-in & résumé?",
        "body": "Hello,\nWould spring work? &bcc=other #draft",
        "recipient": "pat+test@example.invalid",
        "destination": "gmail",
    }
    opened = []

    def launch(uri):
        opened.append(uri)
        return True

    def set_launcher(launcher):
        if os.name == "nt":
            monkeypatch.setattr(os, "startfile", launcher)
        else:
            monkeypatch.setattr(webbrowser, "open", launcher)

    set_launcher(launch)
    assert app.client.post(PREFIX + compose, json=draft).status_code == 403
    company = app.post(contact_path, {"name": "Pat Example", "email": "updated+test@example.invalid"})
    for destination in ("gmail", "mail-client", "copy"):
        app.post(compose, draft | {"destination": destination}, status=409)
    assert not opened
    draft["recipient"] = company["contacts"][0]["email"]
    synthetic = "synthetic-outreach-secret"
    for blocked in (
        draft | {"body": f"Refresh token: {synthetic}"},
        draft | {"subject": "Synthetic credential\nBcc: other"},
        draft | {"body": "Résumé? " * 500},
    ):
        response = app.post(compose, blocked, status=422 if "\n" in blocked["subject"] else 400)
        assert synthetic not in str(response)
    assert not opened
    assert app.post(compose, draft) == {"requested": True}
    [url] = opened
    parsed = urlsplit(url)
    assert (parsed.scheme, parsed.netloc, parsed.path, parsed.fragment) == (
        "https",
        "mail.google.com",
        "/mail/",
        "",
    )
    assert parse_qs(parsed.query) == {
        "view": ["cm"],
        "fs": ["1"],
        "to": [draft["recipient"]],
        "su": [draft["subject"]],
        "body": [draft["body"]],
    }
    assert app.post(compose, draft | {"destination": "copy"}) == {"requested": True}
    assert opened == [url]

    def failed(uri):
        raise OSError(uri)

    set_launcher(failed)
    assert app.post(compose, draft, status=400) == {
        "detail": "Couldn't open Gmail. Use Copy draft to paste it."
    }
    assert url not in caplog.text and synthetic not in caplog.text
    assert app.get(path) == company


def test_desktop_launch_upgrades_older_data_and_preserves_outreach_on_later_upgrade(tmp_path, monkeypatch):
    root = make_workspace(tmp_path)
    register(root)
    monkeypatch.setattr(workspace_data, "on_launch", lambda _root: None)  # No scheduled task interaction.
    metadata_path = root / STATE_DIR / "workspace.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    tool = next(tool for tool in metadata["tools"] if tool["name"] == "opportunity-discovery")
    tool["data_version"] = 10  # The ten collection migrations in 0.6.0.
    metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
    assert pending_migrations(root) == ["opportunity-discovery"]
    with pytest.raises(MigrationNeeded):
        require_current_data(root)
    prepare_launch(root)
    require_current_data(root)
    assert not (root / OUTREACH).exists()
    app = Section(root)
    company = app.post("/outreach", {"name": "Synthetic Migration Co"})
    app.post(f"/outreach/{company['id']}/contacts", {"name": "Pat Example", "email": "pat@example.invalid"})
    before = (root / OUTREACH).read_bytes()
    saved = load(root)

    migrations = workspace_data.migrations()
    monkeypatch.setattr(workspace_data, "migrations", lambda: [*migrations, "outreach/synthetic-later"])
    assert pending_migrations(root) == ["opportunity-discovery"]
    prepare_launch(root)
    require_current_data(root)
    assert load(root) == saved and (root / OUTREACH).read_bytes() == before
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    with zipfile.ZipFile(root / metadata["migration_backup"]) as backup:
        assert backup.read(OUTREACH) == before
    assert Section(root).get("/outreach")["companies"][0]["id"] == company["id"]
