"""Local search: what is found, how it is labeled, and how the index stays current."""

import os
import sqlite3
import threading
import zipfile
from contextlib import closing

import pytest
from pypdf import PdfWriter

from student_workspace import context, search
from student_workspace.cli import main
from student_workspace.recovery import backup_workspace
from student_workspace.search import find, index_path
from student_workspace.sources import import_source, register_source
from student_workspace.state import WorkspaceStateError
from student_workspace.workspace import initialize_workspace


@pytest.fixture
def root(tmp_path, monkeypatch):
    root = tmp_path / "Student Workspace"
    initialize_workspace(root)
    monkeypatch.setattr(context, "_entry_points", lambda: [])
    return root


def write(root, relative, text):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def paths(result):
    return [item["path"] for item in result["evidence"]]


def only(result):
    assert len(result["evidence"]) == 1, result["evidence"]
    return result["evidence"][0]


def test_an_unregistered_note_and_a_registered_source_come_from_one_lookup(root):
    write(root, "inbox/advisor.md", "The advisor said glaciology credit may transfer.\n")
    write(root, "sources/mail/glaciology.md", "Official glaciology approval letter.\n")
    register_source(root, "sources/mail/glaciology.md")
    write(root, "applications/lab/draft.tex", "\\section{Interest} Glaciology fieldwork.\n")
    result = find(root, "glaciology")
    assert {item["path"]: item["status"] for item in result["evidence"]} == {
        "inbox/advisor.md": "note",
        "sources/mail/glaciology.md": "registered-source",
        "applications/lab/draft.tex": "note",
    }


def test_a_superseded_note_explains_the_past_and_the_record_is_current(root):
    write(
        root,
        "knowledge/abroad/first.md",
        "---\nid: first\ntitle: First host choice\nsuperseded_by: current\n---\nHost Alpha was preferred.\n",
    )
    write(
        root,
        "knowledge/abroad/current.md",
        "---\nid: current\ntitle: Host choice\n---\nHost Beta is the choice. Host Alpha filled.\n",
    )
    result = find(root, "Host Alpha")
    labels = {item["path"]: (item["status"], item["notes"]) for item in result["evidence"]}
    assert labels["knowledge/abroad/first.md"] == ("historical-note", ["marked superseded"])
    assert labels["knowledge/abroad/current.md"] == ("current-record", [])
    assert [row["id"] for row in find(root, "host choice")["records"]] == ["current", "first"]


def test_partial_supersession_names_what_was_replaced(root, monkeypatch):
    write(root, "sources/rules.md", "Enrollment caps and housing rules.\n")
    register_source(root, "sources/rules.md")
    found = {
        "records": [],
        "superseded": [{"path": "sources/rules.md", "scope": "Enrollment caps only", "by": "u1"}],
        "unavailable": [{"tool": "demo", "error": "unreadable"}],
        "warnings": [],
    }
    monkeypatch.setattr(search, "all_records", lambda _root: found)
    result = find(root, "housing")
    assert only(result)["notes"] == ["superseded for: Enrollment caps only"]
    assert only(result)["status"] == "registered-source"
    assert result["unavailable"] == found["unavailable"]


def test_a_changed_source_is_not_presented_as_the_registered_one(root):
    path = write(root, "sources/rules.md", "Original housing rule.\n")
    register_source(root, "sources/rules.md")
    path.write_text("Edited housing rule, longer.\n", encoding="utf-8")
    assert only(find(root, "housing"))["notes"] == ["changed since it was registered"]


def test_edits_moves_and_deletions_show_up_in_the_next_search(root):
    path = write(root, "inbox/plan.md", "Consider the volcanology minor.\n")
    assert paths(find(root, "volcanology")) == ["inbox/plan.md"]
    path.write_text("Consider the astronomy minor instead.\n", encoding="utf-8")
    assert paths(find(root, "volcanology")) == []
    assert paths(find(root, "astronomy")) == ["inbox/plan.md"]
    moved = root / "knowledge" / "plan.md"
    path.rename(moved)
    assert paths(find(root, "astronomy")) == ["knowledge/plan.md"]
    moved.unlink()
    result = find(root, "astronomy")
    assert result["evidence"] == [] and result["index"]["removed"] == 1
    assert b"volcanology" not in index_path(root).read_bytes()
    assert b"astronomy" not in index_path(root).read_bytes()


def test_unchanged_files_do_not_need_text_extraction_again(root):
    write(root, "inbox/a.md", "alpha\n")
    assert find(root, "alpha")["index"]["read"] > 0
    assert find(root, "alpha")["index"]["read"] == 0


def test_same_size_edit_with_preserved_timestamp_replaces_cached_text(root):
    path = write(root, "inbox/plan.md", "volcanology\n")
    assert paths(find(root, "volcanology")) == ["inbox/plan.md"]
    before = path.stat()
    path.write_bytes(b"carboncycle\n")
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert (path.stat().st_size, path.stat().st_mtime_ns) == (before.st_size, before.st_mtime_ns)
    assert paths(find(root, "carboncycle")) == ["inbox/plan.md"]
    assert paths(find(root, "volcanology")) == []


def test_backups_caches_hidden_folders_and_generated_files_are_left_out(root):
    for relative in (
        "backups/old/note.md",
        "work/cache/note.md",
        "artifacts/planner/history/build-1/note.md",
        "work/node_modules/x/readme.md",
        ".work/note.md",
        ".student-workspace/state.json",
        "inbox/.secret.md",
        "WORKSPACE.md",
    ):
        write(root, relative, "zymurgy\n")
    write(root, "work/note.md", "zymurgy one\n")
    write(root, "artifacts/planner/note.md", "zymurgy two\n")
    assert sorted(paths(find(root, "zymurgy"))) == ["artifacts/planner/note.md", "work/note.md"]


def test_identical_copies_are_one_result_shown_as_the_most_reliable(root, tmp_path):
    write(root, "archive/a-copy.md", "Scholarship renewal terms.\n")
    original = write(root, "inbox/letter.md", "Scholarship renewal terms.\n")
    stored = import_source(root, original, folder="mail")["stored_path"]
    item = only(find(root, "scholarship renewal"))
    assert (item["path"], item["status"]) == (stored, "registered-source")
    assert sorted(item["copies"]) == ["archive/a-copy.md", "inbox/letter.md"]


def test_archived_notes_are_historical(root):
    write(root, "archive/2031/plan.md", "Old paleontology plan.\n")
    assert only(find(root, "paleontology"))["status"] == "historical-note"


@pytest.mark.parametrize(
    "query",
    [
        '"',
        "AND",
        "NOT fall",
        "a:b",
        "title:x",
        "fall*",
        "(",
        "x OR",
        "NEAR(a b)",
        "don't",
        "C++",
        "数学",
        "--",
    ],
)
def test_search_syntax_in_a_question_is_only_text(root, query):
    write(root, "inbox/a.md", "Fall notes, and math (C++). 数学\n")
    if any(char.isalnum() for char in query):
        find(root, query)
    else:
        with pytest.raises(WorkspaceStateError, match="at least one word"):
            find(root, query)


def test_a_question_finds_notes_that_share_only_some_of_its_words(root):
    write(root, "inbox/visa.md", "Visa appointment needs the admission letter.\n")
    write(root, "inbox/both.md", "Visa deadline is in May.\n")
    result = find(root, "What is the visa deadline?")
    assert paths(result) == ["inbox/both.md", "inbox/visa.md"]
    assert paths(find(root, "appointments"))[0] == "inbox/visa.md"


def test_a_question_in_everyday_words_finds_a_note_in_other_words(root):
    write(root, "inbox/exchange.md", "Exchange tuition and fees are paid to the home campus.\n")
    write(root, "inbox/lunch.md", "Lunch with Sam on Friday.\n")
    assert paths(find(root, "How much will going overseas cost?")) == ["inbox/exchange.md"]


def test_notes_with_the_students_own_words_rank_before_related_ones(root):
    write(root, "inbox/related.md", "Tuition went up this year.\n")
    write(root, "inbox/own.md", "The cost of the trip is listed here.\n")
    assert paths(find(root, "trip cost")) == ["inbox/own.md", "inbox/related.md"]


def test_related_words_leave_out_the_query_and_unknown_words():
    from student_workspace.search_terms import related

    widened = related("cost")
    assert "fees" in widened and "tuition" in widened
    assert "cost" not in widened
    assert related("glaciology") == []


def test_results_point_at_the_right_line_and_heading(root):
    filler = "Ordinary sentence about nothing in particular.\n" * 80
    text = f"# Start\n{filler}\n## Costs\nThe bursary covers rent.\n"
    write(root, "knowledge/costs.md", text)
    item = only(find(root, "bursary"))
    assert item["heading"] == "Costs"
    assert text.splitlines()[item["line"] - 1] == "## Costs"
    assert "bursary covers rent" in item["excerpt"]


def test_one_very_long_line_is_searchable_to_its_end(root):
    write(root, "inbox/data.json", '{"a": "' + "word " * 5000 + 'omega"}')
    assert paths(find(root, "omega")) == ["inbox/data.json"]


def test_words_in_the_file_name_count(root):
    write(root, "inbox/visiting_enrollment-notes.txt", "See attached.\n")
    assert paths(find(root, "visiting enrollment")) == ["inbox/visiting_enrollment-notes.txt"]


def test_other_encodings_and_formats_are_read(root):
    (root / "inbox/utf16.txt").write_bytes("Kayaking club".encode("utf-16"))
    write(root, "inbox/page.html", "<script>kayaking()</script>\n<p>Caf&eacute; job</p>")
    with zipfile.ZipFile(root / "inbox/letter.docx", "w") as archive:
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
            "<w:p><w:r><w:t>Fellow</w:t></w:r><w:r><w:t>ship offer</w:t></w:r></w:p></w:body></w:document>",
        )
    assert paths(find(root, "kayaking")) == ["inbox/utf16.txt"]
    assert paths(find(root, "café")) == ["inbox/page.html"]
    assert paths(find(root, "fellowship")) == ["inbox/letter.docx"]


def test_pdf_text_is_searchable(root):
    import typst

    typst.compile(b"Practicum in hydrology", output=str(root / "inbox/plan.pdf"))
    assert paths(find(root, "hydrology")) == ["inbox/plan.pdf"]


def test_unreadable_files_are_counted_and_do_not_stop_search(root, monkeypatch, capfd):
    write(root, "inbox/ok.md", "hydrology\n")
    (root / "inbox/broken.pdf").write_bytes(b"%PDF-1.7 broken")
    (root / "inbox/broken.docx").write_bytes(b"not a zip")
    with zipfile.ZipFile(root / "inbox/entity.docx", "w") as archive:
        archive.writestr("word/document.xml", '<!DOCTYPE a [<!ENTITY b "hydrology">]><a>&b;</a>')
    with PdfWriter() as writer:
        writer.add_blank_page(width=10, height=10)
        writer.write(root / "inbox/blank.pdf")
        writer.encrypt("secret")
        writer.write(root / "inbox/locked.pdf")
    monkeypatch.setattr(search, "MAX_TEXT_BYTES", 5000)
    write(root, "inbox/large.txt", "hydrology " * 1000)
    result = find(root, "hydrology")
    assert paths(result) == ["inbox/ok.md"]
    assert result["index"]["unreadable"] == 6
    assert result["skipped_files"][0] == {
        "path": "inbox/blank.pdf",
        "reason": "no searchable text in the PDF",
    }
    assert len(result["skipped_files"]) == 5
    assert capfd.readouterr().err == ""
    assert main(["find", str(root), "hydrology"]) == 0
    output = capfd.readouterr().out
    assert "Skipped files (6 total)" in output
    assert "inbox/blank.pdf: no searchable text in the PDF" in output
    assert "inbox/large.txt: larger than" in output
    with closing(sqlite3.connect(index_path(root))) as db:
        db.execute("PRAGMA user_version = 2")
        db.execute("UPDATE files SET skipped = NULL WHERE path = 'inbox/blank.pdf'")
        db.commit()
    assert find(root, "hydrology")["index"]["unreadable"] == 6


@pytest.mark.parametrize("damage", [b"not a database at all" * 50, b""])
def test_a_damaged_index_is_rebuilt(root, damage):
    write(root, "inbox/a.md", "hydrology\n")
    find(root, "hydrology")
    index_path(root).write_bytes(damage)
    assert paths(find(root, "hydrology")) == ["inbox/a.md"]


def test_an_index_missing_a_table_is_rebuilt(root):
    write(root, "inbox/a.md", "hydrology\n")
    find(root, "hydrology")
    db = sqlite3.connect(index_path(root))
    db.execute("DROP TABLE passages")
    db.commit()
    db.close()
    assert paths(find(root, "hydrology")) == ["inbox/a.md"]


def test_an_older_index_is_replaced(root, monkeypatch):
    write(root, "inbox/a.md", "hydrology\n")
    find(root, "hydrology")
    monkeypatch.setattr(search, "INDEX_VERSION", search.INDEX_VERSION + 1)
    result = find(root, "hydrology")
    assert paths(result) == ["inbox/a.md"] and result["index"]["read"] > 0


def test_upgrading_an_old_index_removes_previously_deleted_text(root):
    path = index_path(root)
    marker = b"obsoleteuniqueexcerpt"
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA secure_delete = OFF")
        for statement in search._SCHEMA[:-1]:
            db.execute(statement)
        db.execute("PRAGMA user_version = 1")
        db.execute("INSERT INTO passages(body) VALUES (?)", (marker.decode(),))
        db.commit()
        db.execute("DELETE FROM passages")
        db.commit()
    assert marker in path.read_bytes()

    find(root, "obsoleteuniqueexcerpt")

    assert marker not in path.read_bytes()


@pytest.mark.parametrize("attempt", range(5))
def test_searches_at_the_same_time_agree(root, attempt):
    for number in range(30):
        write(root, f"inbox/{number}.md", f"hydrology {number}\n")
    results, errors = [], []

    def run():
        try:
            results.append(len(find(root, "hydrology", limit=50)["evidence"]))
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=run) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert (results, errors) == ([30, 30, 30, 30], [])


def test_the_index_is_private_state_and_stays_out_of_backups(root, tmp_path):
    write(root, "inbox/a.md", "hydrology\n")
    find(root, "hydrology")
    assert index_path(root).is_file()
    backup_workspace(root, tmp_path / "backup.zip", kind="full")
    with zipfile.ZipFile(tmp_path / "backup.zip") as archive:
        assert not [name for name in archive.namelist() if "search.sqlite3" in name]


def test_searching_changes_no_student_file(root):
    write(root, "inbox/a.md", "hydrology\n")
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    find(root, "hydrology")
    after = {p: p.read_bytes() for p in root.rglob("*") if p.is_file() and p != index_path(root)}
    assert after == before


@pytest.mark.skipif(os.name != "nt", reason="Junctions are a Windows feature")
def test_junctions_out_of_the_workspace_are_not_followed(root, tmp_path):
    import _winapi

    write(tmp_path, "outside/private.md", "hydrology\n")
    _winapi.CreateJunction(str(tmp_path / "outside"), str(root / "inbox" / "link"))
    assert find(root, "hydrology")["evidence"] == []


def test_command_output_and_limits(root, capsys):
    write(root, "inbox/a.md", "Hydrology notes\n")
    assert main(["find", str(root), "hydrology", "notes"]) == 0
    assert "inbox/a.md:1  [note]" in capsys.readouterr().out
    assert main(["find", str(root), "nothingatall"]) == 0
    assert "nothing found" in capsys.readouterr().out
    assert main(["find", str(root), "x", "--limit", "0"]) == 1
