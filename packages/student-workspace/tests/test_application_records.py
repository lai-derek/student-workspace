"""The shared application record: start, status, linking, damage, duplicates, forgetting, search."""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import jsonschema
import pytest

from student_workspace import applications as records
from student_workspace import context, state
from student_workspace.agent_requests import create_request, list_requests
from student_workspace.applications import ApplicationError
from student_workspace.cli import main
from student_workspace.recovery import backup_workspace, restore_workspace_backup
from student_workspace.search import find
from student_workspace.state import WorkspaceStateError, atomic_json, workspace_lock
from student_workspace.studio.store import Studio
from student_workspace.studio.usage import delete_version, linked_resume, use_version, used_by
from student_workspace.workspace import initialize_workspace

SCHEMA = json.loads(
    (Path(__file__).parent.parent / "schemas" / "application.schema.json").read_text(encoding="utf-8")
)
OPP = "opp_" + "1" * 32
OTHER = "opp_" + "2" * 32


@pytest.fixture
def root(tmp_path: Path) -> Path:
    path = tmp_path / "Student Workspace"
    initialize_workspace(path)
    return path


def facts(**overrides: object) -> dict[str, object]:
    return {
        "title": "Hardware Intern 2027",
        "organization": "Example Corp",
        "link": "https://synthetic.example/jobs/1",
        "deadline": {"date": "2027-01-15", "time": None, "time_zone": None, "source": "stated"},
        "posting_text": "We build sensors. Interns design boards.",
        "notes": [],
        **overrides,
    }


@pytest.fixture
def board(root: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, dict[str, object]]:
    """A registered tool that publishes two opportunities; tests change them in place."""
    items = {OPP: facts(), OTHER: facts(title="Firmware Intern")}
    module = SimpleNamespace(
        INTERFACE_VERSION=1,
        records=lambda _root: {"records": [], "superseded": []},
        opportunity_facts=lambda _root, ids: {key: items[key] for key in ids if key in items},
    )
    register(root, monkeypatch, module)
    return items


def register(root: Path, monkeypatch: pytest.MonkeyPatch, module: object) -> None:
    path = root / ".student-workspace/workspace.json"
    metadata = json.loads(path.read_text(encoding="utf-8"))
    metadata["tools"] = [{"name": "board-tool", "version": "0", "path": "tools/board-tool", "options": []}]
    path.write_text(json.dumps(metadata), encoding="utf-8")
    point = SimpleNamespace(name="board-tool", load=lambda: module)
    monkeypatch.setattr(context, "_entry_points", lambda: [point])


def stored(root: Path, application: dict) -> dict:
    return json.loads((root / application["path"] / "application.json").read_text(encoding="utf-8"))


# ---------- starting ----------


def test_start_creates_the_folder_record_and_posting_and_no_resume(root: Path, board: dict) -> None:
    application = records.start_application(root, opportunity_id=OPP)
    assert application["path"] == "applications/example-corp-hardware-intern-2027"
    record = stored(root, application)
    jsonschema.validate(record, SCHEMA, format_checker=jsonschema.FormatChecker())
    assert record["status"] == "in-progress" and record["resume"] is None
    assert record["posting"]["kind"] == "excerpt" and record["posting"]["text"].startswith("We build")
    assert record["deadline"]["source"] == "stated"
    assert record["link"] == "https://synthetic.example/jobs/1"
    assert [path.name for path in (root / application["path"]).iterdir()] == ["application.json"]
    assert not (root / ".student-workspace/student-workspace/studio.sqlite3").exists()


def test_an_application_needs_no_opportunity_or_resume(root: Path) -> None:
    application = records.start_application(root, title="Summer Research: Côté Lab!", status="submitted")
    assert application["path"] == "applications/summer-research-cote-lab"
    assert application["status"] == "submitted" and application["opportunity_id"] is None
    with pytest.raises(ApplicationError, match="title can't be empty"):
        records.start_application(root, title="  ")
    with pytest.raises(ApplicationError, match="http"):
        records.start_application(root, title="x", link="javascript:alert(1)")


def test_one_open_application_per_opportunity_and_the_old_one_stays_in_history(
    root: Path, board: dict
) -> None:
    first = records.start_application(root, opportunity_id=OPP)
    with pytest.raises(ApplicationError, match="already has an open application"):
        records.start_application(root, opportunity_id=OPP, folder="applications/second")
    for close in ("rejected", "withdrawn", "archive"):
        current = records.for_opportunity(records.list_applications(root), OPP)["application"]
        if close == "archive":
            records.set_archived(root, current["application_id"], True)
        else:
            records.set_status(root, current["application_id"], close)
        records.start_application(root, opportunity_id=OPP, folder=f"applications/after-{close}")
    found = records.for_opportunity(records.list_applications(root), OPP)
    assert found["application"]["path"] == "applications/after-archive"
    assert len(found["earlier"]) == 3
    # Reopening an old one would make two open applications.
    with pytest.raises(ApplicationError, match="already has an open application"):
        records.set_status(root, first["application_id"], "in-progress")


def test_a_taken_folder_name_gets_a_number(root: Path, board: dict) -> None:
    folder = root / "applications/example-corp-hardware-intern-2027"
    folder.mkdir()
    (folder / "notes.md").write_text("mine", encoding="utf-8")
    # The student's own folder is left alone unless they name it.
    first = records.start_application(root, opportunity_id=OPP)
    assert first["path"].endswith("-2027-2") and [p.name for p in folder.iterdir()] == ["notes.md"]
    board[OTHER]["title"] = "Hardware Intern 2027"
    with pytest.raises(ApplicationError, match="already in use"):
        records.start_application(root, opportunity_id=OTHER, folder=first["path"])
    assert records.start_application(root, opportunity_id=OTHER)["path"].endswith("-2027-3")
    named = records.start_application(root, title="Mine", folder=folder.relative_to(root).as_posix())
    assert named["path"].endswith("-2027") and (folder / "notes.md").read_text() == "mine"


def test_add_existing_folder_adds_only_the_record(root: Path) -> None:
    folder = root / "applications/old-lab"
    (folder / "drafts").mkdir(parents=True)
    (folder / "drafts/essay.md").write_bytes(b"keep\r\n")
    assert records.folders_without_record(root) == ["applications/old-lab"]
    assert records.list_applications(root)["applications"] == []  # never added automatically
    application = records.add_existing_folder(root, "applications/old-lab")
    assert application["title"] == "old-lab"
    assert sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*")) == [
        "application.json",
        "drafts",
        "drafts/essay.md",
    ]
    assert (folder / "drafts/essay.md").read_bytes() == b"keep\r\n"
    with pytest.raises(ApplicationError, match="already an application"):
        records.add_existing_folder(root, "applications/old-lab")
    with pytest.raises(ApplicationError, match="doesn't exist"):
        records.add_existing_folder(root, "applications/missing")
    assert records.folders_without_record(root) == []


@pytest.mark.parametrize(
    "folder", ["applications/../knowledge", "knowledge/x", "applications\\x", "applications"]
)
def test_folders_outside_applications_are_refused(root: Path, folder: str) -> None:
    for call in (
        lambda: records.start_application(root, title="x", folder=folder),
        lambda: records.add_existing_folder(root, folder),
    ):
        with pytest.raises(WorkspaceStateError):
            call()


# ---------- changing ----------


def test_any_status_can_follow_any_other_and_every_change_is_kept(root: Path) -> None:
    identifier = records.start_application(root, title="Lab")["application_id"]
    for before in records.STATUSES:
        for after in records.STATUSES:
            records.set_status(root, identifier, before)
            records.set_status(root, identifier, after)
    application = records.set_status(
        root, identifier, "interview", on="2027-02-01", interview_on="2027-02-10", note="Phone screen"
    )
    assert len(application["history"]) == 1 + 2 * len(records.STATUSES) ** 2 + 1
    assert application["history"][-1] | {"recorded_at": ""} == {
        "status": "interview",
        "on": "2027-02-01",
        "interview_on": "2027-02-10",
        "note": "Phone screen",
        "recorded_at": "",
    }
    assert application["interview_on"] == "2027-02-10"
    for bad in (
        lambda: records.set_status(root, identifier, "ghosted"),
        lambda: records.set_status(root, identifier, "submitted", on="yesterday"),
        lambda: records.set_status(root, identifier, "offered", interview_on="2027-02-10"),
    ):
        with pytest.raises(ApplicationError):
            bad()
    assert stored(root, application)["status"] == "interview"


def test_offered_stays_open_until_archived_or_withdrawn(root: Path) -> None:
    identifier = records.start_application(root, title="Lab")["application_id"]
    assert records.set_status(root, identifier, "offered")["open"] is True
    assert records.set_archived(root, identifier, True)["open"] is False
    assert records.set_archived(root, identifier, False)["open"] is True
    assert records.set_status(root, identifier, "withdrawn")["open"] is False


def test_the_students_deadline_stays_and_the_difference_is_shown(root: Path, board: dict) -> None:
    identifier = records.start_application(root, opportunity_id=OPP)["application_id"]

    def shown() -> dict:
        return records.describe(root, records.find_application(root, identifier))

    assert shown()["effective_deadline"]["source"] == "stated"
    board[OPP]["deadline"] = {"date": "2027-01-20", "source": "verified"}
    assert shown()["effective_deadline"] == {
        "date": "2027-01-20",
        "time": None,
        "time_zone": None,
        "source": "verified",
    }
    records.set_details(
        root, identifier, deadline={"date": "2027-01-10", "time": "23:59", "time_zone": "America/Los_Angeles"}
    )
    view = shown()
    assert view["effective_deadline"]["date"] == "2027-01-10"
    assert view["effective_deadline"]["source"] == "student"
    assert "The board's verified deadline is 2027-01-20; yours is 2027-01-10." in view["notes"]
    with pytest.raises(ApplicationError, match="23:59"):
        records.set_details(root, identifier, deadline={"date": "2027-01-10", "time": "25:00"})


def test_board_changes_add_notes_and_never_change_the_application(root: Path, board: dict) -> None:
    application = records.start_application(root, opportunity_id=OPP)
    before = stored(root, application)
    board[OPP]["posting_text"] = "A different posting."
    board[OPP]["notes"] = ["This opportunity is marked Done on the board."]
    view = records.describe(root, records.find_application(root, application["application_id"]))
    assert any("posting on the board changed" in note for note in view["notes"])
    assert "This opportunity is marked Done on the board." in view["notes"]
    del board[OPP]
    view = records.describe(root, records.find_application(root, application["application_id"]))
    assert view["opportunity"] is None and "no longer on the board" in view["notes"][0]
    assert view["effective_deadline"]["date"] == "2027-01-15"  # the copy made at the start
    assert stored(root, application) == before
    relinked = records.link_opportunity(root, application["application_id"], OTHER)
    assert relinked["opportunity_id"] == OTHER and stored(root, relinked)["posting"] == before["posting"]
    with pytest.raises(ApplicationError, match="not on the board"):
        records.link_opportunity(root, application["application_id"], "opp_" + "9" * 32)


def test_a_broken_board_tool_is_reported_and_hides_nothing(
    root: Path, board: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    identifier = records.start_application(root, opportunity_id=OPP)["application_id"]

    def broken(_root: Path, _ids: list[str]) -> dict:
        raise RuntimeError("synthetic failure")

    register(root, monkeypatch, SimpleNamespace(INTERFACE_VERSION=1, opportunity_facts=broken))
    view = records.describe(root, records.find_application(root, identifier))
    assert view["title"] == "Hardware Intern 2027" and "synthetic failure" in view["notes"][0]
    records.set_status(root, identifier, "submitted")
    with pytest.raises(ApplicationError, match="synthetic failure"):
        records.start_application(root, opportunity_id=OTHER)


def test_unknown_fields_and_custom_data_survive_changes(root: Path) -> None:
    application = records.start_application(root, title="Lab")
    path = root / application["path"] / "application.json"
    record = stored(root, application)
    atomic_json(path, {**record, "from_a_later_version": {"x": 1}, "custom": {"mine": True}})
    records.set_status(root, application["application_id"], "submitted")
    record = stored(root, application)
    assert record["from_a_later_version"] == {"x": 1} and record["custom"] == {"mine": True}


def test_pasting_the_posting_replaces_the_one_copy(root: Path, board: dict) -> None:
    identifier = records.start_application(root, opportunity_id=OPP)["application_id"]
    application = records.set_posting(root, identifier, "Line one\r\n\r\nLine two")
    assert application["posting"]["kind"] == "full"
    with pytest.raises(ApplicationError, match="posting can't be empty"):
        records.set_posting(root, identifier, " ")
    # A change on the board is still noticed after the student pasted the full text.
    board[OPP]["posting_text"] = "Changed."
    view = records.describe(root, records.find_application(root, identifier))
    assert any("changed after this copy" in note for note in view["notes"])


# ---------- damage, duplicates, links, interruption ----------


@pytest.mark.parametrize(
    "content",
    [
        b"{",
        b"",
        b"[]",
        b"\xff\xfe\x00bad",
        b'{"schema_version": "2.0"}',
    ],
)
def test_a_damaged_record_is_reported_and_never_overwritten(root: Path, content: bytes) -> None:
    good = records.start_application(root, title="Good")
    bad = records.start_application(root, title="Bad")
    path = root / bad["path"] / "application.json"
    path.write_bytes(content)
    listing = records.list_applications(root)
    assert [item["title"] for item in listing["applications"]] == ["Good"]
    assert [row["path"] for row in listing["problems"]] == [bad["path"]]
    for change in (
        lambda: records.set_status(root, bad["application_id"], "submitted"),
        lambda: records.add_existing_folder(root, bad["path"]),
        lambda: records.start_application(root, title="Bad", folder=bad["path"]),
        lambda: records.forget_application(root, bad["application_id"]),
    ):
        with pytest.raises(WorkspaceStateError):
            change()
    assert path.read_bytes() == content
    assert records.folders_without_record(root) == []
    records.set_status(root, good["application_id"], "submitted")


@pytest.mark.parametrize(
    "change",
    [
        {"status": "submitted"},  # disagrees with history
        {"history": []},
        {"application_id": "app_../../x"},
        {"archived": "no"},
        {"deadline": {"date": "soon"}},
        {"link": "javascript:alert(1)"},
        {"next_action": {"text": "x"}},
        {"updated_at": "yesterday"},
    ],
)
def test_a_record_edited_into_nonsense_is_refused_as_damaged(root: Path, change: dict) -> None:
    application = records.start_application(root, title="Lab")
    path = root / application["path"] / "application.json"
    path.write_text(json.dumps({**stored(root, application), **change}), encoding="utf-8")
    before = path.read_bytes()
    assert len(records.list_applications(root)["problems"]) == 1
    with pytest.raises(WorkspaceStateError):
        records.set_details(root, application["application_id"], title="New")
    assert path.read_bytes() == before


def test_a_damaged_record_blocks_a_second_application_for_its_opportunity(root: Path, board: dict) -> None:
    application = records.start_application(root, opportunity_id=OPP)
    path = root / application["path"] / "application.json"
    path.write_text(path.read_text(encoding="utf-8")[:-40], encoding="utf-8")
    found = records.for_opportunity(records.list_applications(root), OPP)
    assert found["application"] is None and "can't be read" in found["error"]
    with pytest.raises(ApplicationError, match="damaged"):
        records.start_application(root, opportunity_id=OPP, folder="applications/second")


def test_a_renamed_folder_is_the_same_application(root: Path) -> None:
    application = records.start_application(root, title="Lab")
    (root / application["path"]).rename(root / "applications/renamed by hand")
    found = records.find_application(root, application["application_id"])
    assert found["path"] == "applications/renamed by hand"
    assert records.set_status(root, application["application_id"], "submitted")["status"] == "submitted"


def test_two_folders_with_one_id_are_both_shown_until_the_student_chooses(root: Path) -> None:
    application = records.start_application(root, title="Lab")
    original = root / application["path"]
    copy = root / "applications/lab-copy"
    copy.mkdir()
    (copy / "application.json").write_bytes((original / "application.json").read_bytes())
    (copy / "essay.md").write_text("draft", encoding="utf-8")
    before = {p: p.read_bytes() for p in (root / "applications").rglob("*") if p.is_file()}
    listing = records.list_applications(root)
    assert len(listing["applications"]) == 2
    assert sorted(listing["duplicates"][0]["paths"]) == ["applications/lab", "applications/lab-copy"]
    for change in (
        lambda: records.set_status(root, application["application_id"], "submitted"),
        lambda: records.forget_application(root, application["application_id"]),
    ):
        with pytest.raises(ApplicationError, match="choose which one to keep"):
            change()
    assert {p: p.read_bytes() for p in (root / "applications").rglob("*") if p.is_file()} == before

    records.keep_duplicate(root, "applications/lab-copy")
    assert (copy / "application.json").read_bytes() == before[copy / "application.json"]
    other = json.loads((original / "application.json").read_text(encoding="utf-8"))
    assert other["application_id"] != application["application_id"] and other["archived"] is True
    assert records.list_applications(root)["duplicates"] == []
    with pytest.raises(ApplicationError, match="no other folder"):
        records.keep_duplicate(root, "applications/lab-copy")


@pytest.mark.skipif(os.name != "nt", reason="native Windows junction test")
def test_a_junctioned_application_folder_is_reported_and_never_followed(root: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    inside = records.start_application(root, title="Real")
    for target in (outside, root / inside["path"]):
        link = root / "applications/linked"
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
        listing = records.list_applications(root)
        assert [item["path"] for item in listing["applications"]] == [inside["path"]]
        assert listing["problems"][0]["path"] == "applications/linked"
        assert listing["duplicates"] == []
        for call in (
            lambda: records.start_application(root, title="x", folder="applications/linked"),
            lambda: records.start_application(root, title="x", folder="applications/linked/sub"),
            lambda: records.add_existing_folder(root, "applications/linked"),
        ):
            with pytest.raises(WorkspaceStateError):
                call()
        assert records.folders_without_record(root) == []
        link.rmdir()
    assert list(outside.iterdir()) == []


def test_a_symlinked_record_is_refused(root: Path, tmp_path: Path) -> None:
    application = records.start_application(root, title="Lab")
    path = root / application["path"] / "application.json"
    outside = tmp_path / "outside.json"
    path.replace(outside)
    before = outside.read_bytes()
    try:
        path.symlink_to(outside)
    except OSError as exc:
        pytest.skip(f"symlinks unavailable: {exc}")
    assert len(records.list_applications(root)["problems"]) == 1
    with pytest.raises(WorkspaceStateError):
        records.set_status(root, application["application_id"], "submitted")
    assert outside.read_bytes() == before


def test_an_interrupted_write_keeps_the_previous_record(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    application = records.start_application(root, title="Lab")
    path = root / application["path"] / "application.json"
    before = path.read_bytes()
    with monkeypatch.context() as patch:
        patch.setattr(state, "replace_file", lambda *_args: (_ for _ in ()).throw(OSError("disk full")))
        with pytest.raises(OSError, match="disk full"):
            records.set_status(root, application["application_id"], "submitted")
    assert path.read_bytes() == before
    assert [p.name for p in path.parent.iterdir()] == ["application.json"]
    # A temporary file from a process that died mid-write is not read as a record.
    path.with_suffix(".json.tmp").write_text('{"half', encoding="utf-8")
    assert records.set_status(root, application["application_id"], "submitted")["status"] == "submitted"


def test_a_write_stages_in_a_new_file_of_its_own(tmp_path: Path) -> None:
    """A file already at a predictable staging name, perhaps another writer's, is never written through."""
    path = tmp_path / "record.json"
    other = tmp_path / "other.txt"
    other.write_text("another writer's data", encoding="utf-8")
    staged = path.with_suffix(".json.tmp")
    try:
        os.link(other, staged)
    except OSError:
        staged.write_text("another writer's data", encoding="utf-8")
    state.atomic_json(path, {"saved": True})
    assert json.loads(path.read_text(encoding="utf-8")) == {"saved": True}
    assert other.read_text(encoding="utf-8") == "another writer's data"
    assert staged.read_text(encoding="utf-8") == "another writer's data"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["other.txt", "record.json", "record.json.tmp"]


def test_a_long_file_name_leaves_room_for_its_staging_file(tmp_path: Path) -> None:
    record = tmp_path / ("r" * 235 + ".json")
    notes = tmp_path / ("n" * 236 + ".txt")
    assert len(record.name) == len(notes.name) == 240
    state.atomic_json(record, {"saved": True})
    state.atomic_text(notes, "saved")
    assert json.loads(record.read_text(encoding="utf-8")) == {"saved": True}
    assert notes.read_text(encoding="utf-8") == "saved"
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted([record.name, notes.name])


def test_a_failed_replace_reports_its_own_error_when_cleanup_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another program holding the staging file must not hide why the write failed."""
    path = tmp_path / "record.json"
    real_unlink = Path.unlink

    def held(self: Path, missing_ok: bool = False) -> None:
        if self.suffix == ".tmp":
            raise PermissionError("the staging file is in use")
        real_unlink(self, missing_ok)

    with monkeypatch.context() as patch:
        patch.setattr(state, "replace_file", lambda *_args: (_ for _ in ()).throw(OSError("disk full")))
        patch.setattr(Path, "unlink", held)
        with pytest.raises(OSError, match="disk full"):
            state.atomic_json(path, {"saved": True})
    assert not path.exists()


def test_a_start_interrupted_before_the_record_can_be_repeated(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(records, "atomic_json", lambda *_args: (_ for _ in ()).throw(OSError("disk full")))
        with pytest.raises(OSError, match="disk full"):
            records.start_application(root, title="Lab")
    assert records.list_applications(root)["applications"] == []
    assert records.start_application(root, title="Lab")["path"] == "applications/lab"


def test_concurrent_starts_make_one_application(root: Path, board: dict) -> None:
    barrier = threading.Barrier(8, timeout=20)

    def start(number: int) -> str:
        barrier.wait()
        try:
            return records.start_application(root, opportunity_id=OPP, folder=f"applications/try-{number}")[
                "path"
            ]
        except ApplicationError as exc:
            return str(exc)

    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(start, range(8)))
    assert sum(result.startswith("applications/try-") for result in results) == 1
    assert len(records.list_applications(root)["applications"]) == 1


def test_concurrent_changes_lose_nothing(root: Path) -> None:
    identifier = records.start_application(root, title="Lab")["application_id"]
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda _n: records.set_status(root, identifier, "submitted"), range(24)))
    assert len(records.find_application(root, identifier)["history"]) == 25


def test_a_process_that_dies_holding_the_lock_does_not_block_the_next(root: Path) -> None:
    script = (
        "import os, sys\nfrom pathlib import Path\n"
        "from student_workspace.state import workspace_lock\n"
        "with workspace_lock(Path(sys.argv[1]), 'applications'):\n"
        "    print('held', flush=True)\n    sys.stdin.read()\n"
    )
    holder = subprocess.Popen(
        [sys.executable, "-c", script, str(root)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    )
    assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
    try:
        with (
            pytest.raises(WorkspaceStateError, match="another change"),
            workspace_lock(root, "applications", wait=0.2),
        ):
            pass
    finally:
        holder.kill()
        holder.wait()
    assert records.start_application(root, title="Lab")["status"] == "in-progress"


# ---------- resumes stay independent ----------


def make_version(studio: Studio, name: str) -> str:
    return studio.create_resume(name, header={"name": "Alex Rivera", "contact": []})[1]


def test_one_resume_serves_two_applications_and_outlives_both(root: Path) -> None:
    first = records.start_application(root, title="First")["application_id"]
    second = records.start_application(root, title="Second")["application_id"]
    with Studio(root) as studio:
        version = make_version(studio, "Hardware")
        before = studio.version(version)
        for identifier in (first, second):
            use_version(studio, identifier, version)
        later = studio.new_version(version)
        assert {row["title"] for row in used_by(root)[version]} == {"First", "Second"}
        assert later not in used_by(root)
        records.forget_application(root, first)
        assert [row["title"] for row in used_by(root)[version]] == ["Second"]
        assert studio.version(version) == before
        link = linked_resume(root, records.find_application(root, second))
        assert link and link["deleted"] is False and link["label"].startswith("Hardware")
        with pytest.raises(WorkspaceStateError, match="used by Second"):
            delete_version(studio, version)
        delete_version(studio, version, confirmed=True)
    link = linked_resume(root, records.find_application(root, second))
    assert link and link["deleted"] is True and link["version_id"] == version
    with Studio(root) as studio, pytest.raises(WorkspaceStateError, match="not found"):
        use_version(studio, second, version)


def test_archiving_a_resume_or_application_changes_neither_side(root: Path) -> None:
    application = records.start_application(root, title="Lab")
    with Studio(root) as studio:
        version = make_version(studio, "Research")
        use_version(studio, application["application_id"], version)
        studio.set_archived(studio.version(version)["resume_id"], True)
        records.set_archived(root, application["application_id"], True)
        assert studio.version(version)["resume_name"] == "Research"
    assert (
        linked_resume(root, records.find_application(root, application["application_id"]))["deleted"] is False
    )


# ---------- forgetting ----------


def test_forgetting_names_everything_first_and_keeps_shared_requests(root: Path) -> None:
    one = records.start_application(root, title="One")
    two = records.start_application(root, title="Two")
    target = records.application_target(one)
    own = create_request(root, target, "essay", "Draft", links=records.application_links(one))
    shared = create_request(
        root,
        target,
        "essay",
        "Draft",
        links=records.application_links(one) + records.application_links(two),
    )
    folder = root / one["path"]
    (folder / "submissions/2027-01-01-sub_x").mkdir(parents=True)
    (folder / "submissions/2027-01-01-sub_x/resume.pdf").write_bytes(b"%PDF")
    plan = records.forget_preview(root, one["application_id"])
    assert plan["folder"] == one["path"] and "application.json" in plan["files"]
    assert plan["submissions"] == ["2027-01-01-sub_x"]
    assert plan["requests"] == [own["request_path"]] and plan["kept_requests"] == [shared["request_path"]]
    assert folder.is_dir()  # naming removes nothing

    records.forget_application(root, one["application_id"])
    assert not folder.exists() and not (root / own["request_path"]).exists()
    [row] = list_requests(root, link=("application", two["application_id"]))["requests"]
    assert row["path"] == shared["request_path"] and len(row["links"]) == 1
    assert records.find_application(root, two["application_id"])["title"] == "Two"


def test_an_interrupted_forget_still_lists_the_application(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    application = records.start_application(root, title="Lab")
    folder = root / application["path"]
    (folder / "a").mkdir()
    (folder / "a/one.md").write_text("x", encoding="utf-8")
    with monkeypatch.context() as patch:
        patch.setattr(records.shutil, "rmtree", lambda *_a: (_ for _ in ()).throw(PermissionError("open")))
        with pytest.raises(PermissionError):
            records.forget_application(root, application["application_id"])
    assert records.find_application(root, application["application_id"])["title"] == "Lab"
    records.forget_application(root, application["application_id"])
    assert not folder.exists()


@pytest.mark.skipif(os.name != "nt", reason="native Windows junction test")
def test_forgetting_never_follows_a_junction(root: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep", encoding="utf-8")
    application = records.start_application(root, title="Lab")
    folder = root / application["path"]
    (folder / "sub").mkdir()
    for link in (folder / "link", folder / "sub/link"):
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(outside)], check=True, capture_output=True
        )
    records.forget_application(root, application["application_id"])
    assert not folder.exists() and (outside / "keep.txt").read_text(encoding="utf-8") == "keep"


def test_forgetting_refuses_a_folder_that_contains_another_application(root: Path) -> None:
    outer = records.start_application(root, title="Outer")
    inner = records.start_application(root, title="Inner", folder=f"{outer['path']}/inner")
    with pytest.raises(ApplicationError, match="contains another application"):
        records.forget_application(root, outer["application_id"])
    records.forget_application(root, inner["application_id"])
    records.forget_application(root, outer["application_id"])


# ---------- context, search, backup, commands ----------


def test_context_and_search_find_applications(root: Path, board: dict) -> None:
    application = records.start_application(root, opportunity_id=OPP)
    closed = records.start_application(root, title="Old fellowship")
    records.set_status(root, closed["application_id"], "rejected")
    bad = root / "applications/bad"
    bad.mkdir()
    (bad / "application.json").write_text("{", encoding="utf-8")
    result = context.overview(root)
    assert [row["title"] for row in result["applications"]] == ["Hardware Intern 2027"]
    assert all("application" not in row["id"] for row in result["topics"])
    assert any("applications/bad" in warning for warning in result["warnings"])
    record = context.topic(root, "hardware intern 2027")["record"]
    assert record["path"] == f"{application['path']}/application.json"
    assert record["details"]["application_id"] == application["application_id"]
    found = find(root, "hardware intern")
    assert found["records"][0]["kind"] == "application"
    evidence = {row["path"]: row["status"] for row in found["evidence"]}
    assert evidence[f"{application['path']}/application.json"] == "current-record"
    assert context.topic(root, "old fellowship")["record"]["status"] == "rejected"


def test_backups_cover_applications_and_requests(root: Path, tmp_path: Path) -> None:
    application = records.start_application(root, title="Lab")
    request = create_request(
        root,
        records.application_target(application),
        "essay",
        "Draft",
        links=records.application_links(application),
    )
    for kind in ("state", "full"):
        archive = tmp_path / f"{kind}.zip"
        backup_workspace(root, archive, kind=kind)
        records.set_status(root, application["application_id"], "submitted")
        (root / request["request_path"] / "request.json").unlink()
        restore_workspace_backup(root, archive)
        assert records.find_application(root, application["application_id"])["status"] == "in-progress"
        assert list_requests(root)["requests"][0]["path"] == request["request_path"]


def test_commands_use_the_same_record(root: Path, capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    def run(*args: str) -> dict:
        assert main(["--json", "application", args[0], str(root), *args[1:]]) == 0
        return json.loads(capsys.readouterr().out)

    started = run("start", "--title", "Lab", "--link", "https://synthetic.example/lab")
    identifier = started["application_id"]
    assert main(["application", "status", str(root), identifier, "submitted", "--student-said", " "]) == 1
    capsys.readouterr()
    with pytest.raises(SystemExit):
        main(["application", "status", str(root), identifier, "submitted"])
    capsys.readouterr()
    submitted = run(
        "status", identifier, "submitted", "--student-said", "I sent it last night", "--on", "2027-01-02"
    )
    assert submitted["history"][-1]["on"] == "2027-01-02"
    assert "I sent it last night" in submitted["history"][-1]["note"]
    assert (
        run("next-action", identifier, "Email the lab", "--date", "2027-01-09")["next_action"]["text"]
        == "Email the lab"
    )
    assert run("next-action", identifier, "--clear")["next_action"] is None
    assert run("deadline", identifier, "2027-01-20", "--time", "17:00")["deadline"]["source"] == "student"
    posting = tmp_path / "posting.txt"
    posting.write_text("Full posting text", encoding="utf-8")
    assert run("posting", identifier, str(posting))["posting"]["kind"] == "full"
    assert run("archive", identifier)["archived"] is True
    assert run("list")["applications"] == []
    assert len(run("list", "--all")["applications"]) == 1
    run("unarchive", identifier)
    assert main(["application", "list", str(root)]) == 0
    assert "Lab [submitted]" in capsys.readouterr().out
    assert (
        main(["--json", "apply", "request", str(root), "essay", "Draft it", "--application", identifier]) == 0
    )
    request = json.loads(capsys.readouterr().out)
    assert request["links"] == [{"kind": "application", "id": identifier}]
    assert main(["apply", "request", str(root), "essay", "Draft it"]) == 1


def test_start_application_with_link_only_derives_title_and_folder(root: Path) -> None:
    application = records.start_application(root, link="https://synthetic.example/roles/hardware-intern")
    assert application["link"] == "https://synthetic.example/roles/hardware-intern"
    assert application["title"] == "hardware intern (synthetic.example)"
    assert application["path"] == "applications/hardware-intern-synthetic-example"
    record = stored(root, application)
    jsonschema.validate(record, SCHEMA, format_checker=jsonschema.FormatChecker())
    with pytest.raises(ApplicationError, match="http"):
        records.start_application(root, link="not-a-link")


def test_a_read_waits_briefly_for_a_file_being_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows refuses readers for a moment while a file is replaced; a read retries like a write."""
    path = tmp_path / "record.json"
    state.atomic_json(path, {"saved": True})
    real_read = Path.read_bytes
    refusals = iter([True, True])

    def busy(self: Path, *args: object, **kwargs: object) -> bytes:
        if self == path and next(refusals, False):
            raise PermissionError(13, "Permission denied")
        return real_read(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(state.time, "sleep", lambda _seconds: None)
    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_bytes", busy)
        assert state.read_json(path, {}) == {"saved": True}
        refusals = iter([True] * 20)
        with pytest.raises(state.WorkspaceStateError, match="Permission denied"):
            state.read_json(path, {})


def test_forgetting_refuses_while_a_damaged_application_is_inside(root: Path) -> None:
    outer = records.start_application(root, title="Outer role")
    inner = records.start_application(root, title="Inner role", folder=outer["path"] + "/inner")
    (root / inner["path"] / "essay.md").write_text("the only draft", encoding="utf-8")
    (root / inner["path"] / "application.json").write_text("{", encoding="utf-8")
    for action in (records.forget_preview, records.forget_application):
        with pytest.raises(records.ApplicationError, match="contains another application"):
            action(root, outer["application_id"])
    assert (root / inner["path"] / "essay.md").is_file()
    # Moved out, as the message says, the outer one can go and the inner one stays.
    (root / inner["path"]).rename(root / "applications" / "inner")
    records.forget_application(root, outer["application_id"])
    assert (root / "applications" / "inner" / "essay.md").is_file()


def test_a_title_made_from_the_link_becomes_the_postings_own(tmp_path):
    from student_workspace.workspace import initialize_workspace

    root = tmp_path / "workspace"
    initialize_workspace(root)
    linked = records.start_application(root, link="https://jobs.example.invalid/roles/123")
    named = records.set_posting(root, linked["application_id"], "Firmware Intern\n\nBuild sensor drivers.")
    assert named["title"].startswith("Firmware Intern (")
    # The employer is spelled as the posting spells it, not as the link squashes it.
    board = records.start_application(root, link="https://jobs.example.invalid/acmerobotics/125")
    text = "Firmware Intern\n\nacmerobotics\nAcme Robotics builds sensors."
    renamed = records.set_posting(root, board["application_id"], text)
    assert renamed["title"] == "Firmware Intern (Acme Robotics)"
    # One named before that was so is corrected at launch.
    old = "Firmware Intern (acmerobotics)"
    records._update(root, board["application_id"], lambda row: row.update(title=old))
    records.name_from_postings(root)
    assert records.find_application(root, board["application_id"])["title"] == renamed["title"]
    records.forget_application(root, board["application_id"])
    # A title the student gave is theirs.
    own = records.start_application(root, title="My pick", link="https://jobs.example.invalid/roles/124")
    assert records.set_posting(root, own["application_id"], "Firmware Intern\n\nBuild.")["title"] == "My pick"

    # An application from before that is named at the next launch, once.
    records._update(root, linked["application_id"], lambda row: row.update(title=linked["title"]))
    records.name_from_postings(root)
    titles = {row["application_id"]: row["title"] for row in records.list_applications(root)["applications"]}
    assert titles == {linked["application_id"]: named["title"], own["application_id"]: "My pick"}


def test_an_old_greenhouse_address_is_saved_as_the_one_it_moved_to(tmp_path):
    from student_workspace.workspace import initialize_workspace

    root = tmp_path / "workspace"
    initialize_workspace(root)
    old = "https://boards.greenhouse.io/acmerobotics/jobs/123?gh_jid=123"
    moved = "https://job-boards.greenhouse.io/acmerobotics/jobs/123?gh_jid=123"
    assert records.start_application(root, title="Firmware Intern", link=old)["link"] == moved
    other = "https://boards.greenhouse.io/embed/job_app?token=1"
    assert records.start_application(root, title="Other", link=other)["link"] == other


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows refuses to read a file being replaced")
def test_an_application_is_found_while_it_is_being_saved(root: Path) -> None:
    made = records.start_application(root, title="Example Lab")
    record = root / made["path"] / records.RECORD
    body, saving = record.read_bytes(), threading.Event()

    def save() -> None:
        while not saving.is_set():
            with contextlib.suppress(PermissionError):
                state.atomic_bytes(record, body)

    writer = threading.Thread(target=save)
    writer.start()
    try:
        for _ in range(400):
            assert records.find_application(root, made["application_id"])["title"] == "Example Lab"
    finally:
        saving.set()
        writer.join()


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows renames a path while its file is replaced")
def test_a_record_being_replaced_still_counts_as_inside_the_workspace(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows briefly resolves such a file to its deleted-file path."""
    real = Path.resolve

    def replaced(self: Path, strict: bool = False) -> Path:
        if self.name == "ui.json":
            return Path("//?/C:/$Extend/$Deleted/001B0000002595A5")
        return real(self, strict)

    monkeypatch.setattr(Path, "resolve", replaced)
    assert state.state_path(root, "ui.json") == root / state.STATE_DIR / "ui.json"


@pytest.mark.parametrize("part", ["..", "../..", "x/../../..", ".. ", "../../outside.json"])
def test_a_state_path_never_leaves_the_state_folder(root: Path, part: str) -> None:
    with pytest.raises(WorkspaceStateError):
        state.state_path(root, part)


def test_a_link_typed_without_its_scheme_is_a_link(tmp_path: Path) -> None:
    from student_workspace.state import typed_url

    assert typed_url(" example.com/jobs/123 ") == "https://example.com/jobs/123"
    assert typed_url("http://example.com") == "http://example.com"
    for text in ("javascript:alert(1)", "not-a-link", "Hardware Intern at Example"):
        assert typed_url(text) == text
