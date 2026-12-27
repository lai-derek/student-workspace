"""Application Studio backend: store, markup, rendering, export, import, screening checks, AI handoff."""

from __future__ import annotations

import io
import json
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
from pathlib import Path
from threading import Barrier

import pytest
from pypdf import PdfReader

from student_workspace.cli import main as cli_main
from student_workspace.state import WorkspaceStateError
from student_workspace.studio import ats, db, export, handoff, importer, review
from student_workspace.studio.markup import plain, segments, smarten
from student_workspace.studio.render import Renderer, compile_source, export_source
from student_workspace.studio.store import TEMPLATES, Studio, StudioError
from student_workspace.workspace import initialize_workspace

FIXTURES = Path(__file__).parent / "fixtures" / "studio"
DAY = date(2026, 11, 22)
HEADER = {
    "name": "Alex Rivera",
    "contact": [
        {"text": "alex@example.edu", "url": "mailto:alex@example.edu"},
        {"text": "github.com/example-alex", "url": "https://github.com/example-alex"},
    ],
}


@pytest.fixture(scope="module")
def renderer() -> Renderer:
    return Renderer()


@pytest.fixture
def studio(tmp_path: Path):
    root = tmp_path / "Student Workspace"
    initialize_workspace(root)
    with Studio(root) as opened:
        yield opened


def build(studio: Studio, name: str = "Acme") -> dict[str, str]:
    """A small resume: one education entry, one project with three bullets."""
    resume_id, version_id = studio.create_resume(
        name, header=HEADER, skills=[{"label": "Languages", "value": "Python, C++"}], day=DAY
    )
    edu = studio.add_section(version_id, "Education", "education")
    school = studio.create_entry(
        "education",
        "Example University",
        location="Los Angeles, CA",
        subtitle="B.S. in EE",
        dates="Expected 2030",
    )
    studio.add_entry_to_section(edu, school)
    proj = studio.add_section(version_id, "Projects", "project")
    project = studio.create_entry(
        "project", "Offline Note Taker", url="https://github.com/example-alex/notes"
    )
    studio.add_entry_to_section(proj, project)
    b1 = studio.add_bullet(version_id, project, "Built an **offline** app that writes structured notes.")
    b2 = studio.add_bullet(version_id, project, "Compared nine models; 3.1% word error versus 5.6%.")
    b3 = studio.add_bullet(version_id, project, "Collected 40 labeled photos for a vision pilot.")
    return {"resume": resume_id, "version": version_id, "edu": edu, "proj": proj, "project": project,
            "school": school, "b1": b1, "b2": b2, "b3": b3}  # fmt: skip


def bullet_texts(studio: Studio, version_id: str) -> list[str]:
    version = studio.version(version_id)
    return [
        b["text"] for s in version["sections"] for e in s["entries"] for b in e["bullets"] if not b["hidden"]
    ]


# ---------- database ----------

VERSIONS = [1, 2, 3, 4, 5, 6]


def test_concurrent_first_opens_create_one_studio_database(tmp_path: Path) -> None:
    root = tmp_path / "Student Workspace"
    initialize_workspace(root)
    workers = 12
    start = Barrier(workers, timeout=10)

    def open_studio() -> None:
        start.wait()
        with Studio(root) as studio:
            assert studio.conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
            assert [
                row[0] for row in studio.conn.execute("SELECT version FROM schema_migrations")
            ] == VERSIONS

    with ThreadPoolExecutor(max_workers=workers) as pool:
        opens = [pool.submit(open_studio) for _ in range(workers)]
        for opened in opens:
            opened.result()


def test_first_open_keeps_migrations_invisible_until_commit(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "Student Workspace"
    initialize_workspace(root)
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    names = db.migration_names()
    for name in names:
        (migrations / name).write_bytes((db.MIGRATIONS / name).read_bytes())
    with (migrations / names[-1]).open("a", encoding="utf-8") as script:
        script.write("\nSELECT observe_schema();\n")
    monkeypatch.setattr(db, "MIGRATIONS", migrations)

    path = root / db.DB_RELATIVE
    path.parent.mkdir(parents=True, exist_ok=True)
    observed = []

    with closing(sqlite3.connect(path, autocommit=True)) as writer:
        writer.execute("PRAGMA foreign_keys = ON")
        writer.execute("PRAGMA journal_mode = WAL").fetchone()
        with closing(sqlite3.connect(path, autocommit=True)) as reader:

            def observe_schema() -> None:
                tables = reader.execute("SELECT name FROM sqlite_schema WHERE type = 'table'").fetchall()
                observed.append(tables)

            writer.create_function("observe_schema", 0, observe_schema)
            assert db.migrate(writer) == VERSIONS

            assert observed == [[]]
            assert reader.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall() == [
                (version,) for version in VERSIONS
            ]


def test_opening_current_database_does_not_wait_for_writer(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "Student Workspace"
    initialize_workspace(root)
    with Studio(root) as writer:
        writer.conn.execute("BEGIN IMMEDIATE")
        monkeypatch.setattr(db, "LOCK_TIMEOUT", 0)
        with Studio(root) as reader:
            rows = reader.conn.execute("SELECT version FROM schema_migrations ORDER BY version")
            assert [row[0] for row in rows] == VERSIONS


def test_database_lives_in_the_workspace_and_migrates_once(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "Student Workspace"
    initialize_workspace(root)
    original_migrations = tmp_path / "original-migrations"
    original_migrations.mkdir()
    first = db.MIGRATIONS / "0001_studio.sql"
    (original_migrations / first.name).write_bytes(first.read_bytes())
    with monkeypatch.context() as patch:
        patch.setattr(db, "MIGRATIONS", original_migrations)
        with Studio(root) as studio:
            original = old_resume(studio, "applications/acme")

    assert (root / db.DB_RELATIVE).is_file()
    with pytest.raises(WorkspaceStateError, match="needs updating"):
        Studio(root)  # only the migration step upgrades an existing database
    db.connect(root, upgrade=True).close()

    def read_upgraded() -> None:
        with Studio(root) as studio:
            versions = [row[0] for row in studio.conn.execute("SELECT version FROM schema_migrations")]
            assert versions == VERSIONS
            assert studio.version(original)["pinned"] is False
            assert bullet_texts(studio, original)[0].startswith("Built an **offline**")
            assert studio.version(original)["resume_name"] == "acme"

    with ThreadPoolExecutor(max_workers=4) as pool:
        reads = [pool.submit(read_upgraded) for _ in range(4)]
        for read in reads:
            read.result()


def old_resume(studio: Studio, folder: str) -> str:
    """A resume as 0.2.0 saved it: named by its application folder, with an export on record."""
    c = studio.conn
    suffix = folder.replace("/", "_")
    version = f"ver_{suffix}"
    with c:
        c.execute("INSERT INTO resumes VALUES (?,?,'Own posting text','t','t')", (f"res_{suffix}", folder))
        c.execute(
            "INSERT INTO versions (id, resume_id, name, header, exported_source_sha256,"
            " exported_pdf_sha256, exported_at, created_at, updated_at)"
            " VALUES (?,?,'resume-2026-11-22','{\"name\": \"Alex\"}','a','b','t','t','t')",
            (version, f"res_{suffix}"),
        )
        section, entry, bullet = f"sec_{suffix}", f"ent_{suffix}", f"bul_{suffix}"
        c.execute(
            "INSERT INTO version_sections VALUES (?, ?, 'Projects', 'project', 0, 0)", (section, version)
        )
        c.execute(
            "INSERT INTO entries (id, kind, title, created_at, updated_at)"
            " VALUES (?, 'project', 'Offline Note Taker', 't', 't')",
            (entry,),
        )
        c.execute("INSERT INTO version_entries VALUES (?, ?, 0, 0)", (section, entry))
        c.execute(
            "INSERT INTO bullets VALUES (?, ?, ?, 't', 't')",
            (bullet, entry, "Built an **offline** app that writes structured notes."),
        )
        c.execute(
            "INSERT INTO version_bullets (version_id, bullet_id, position) VALUES (?, ?, 0)",
            (version, bullet),
        )
    return version


def test_a_0_2_0_database_becomes_a_resume_drive_and_loses_nothing(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "Student Workspace"
    initialize_workspace(root)
    old = tmp_path / "migrations-0.2.0"
    old.mkdir()
    for number in ("0001_studio", "0002_pinned_versions"):
        (old / f"{number}.sql").write_bytes((db.MIGRATIONS / f"{number}.sql").read_bytes())
    exported = root / "applications/acme/resume-2026-11-22.pdf"
    exported.parent.mkdir(parents=True)
    exported.write_bytes(b"%PDF exported by 0.2.0")
    folders = ["applications/acme", "applications/labs/acme", "applications/opp_" + "0" * 32]
    with monkeypatch.context() as patch:
        patch.setattr(db, "MIGRATIONS", old)
        with Studio(root) as studio:
            versions = {folder: old_resume(studio, folder) for folder in folders}
            studio.set_pinned(versions[folders[0]], True)

    db.connect(root, upgrade=True).close()
    with Studio(root) as studio:
        names = {r["versions"][0]["id"]: r["name"] for r in studio.resumes()}
        assert names == {versions[folder]: folder.removeprefix("applications/") for folder in folders}
        first = studio.version(versions[folders[0]])
        assert first["pinned"] is True and first["archived"] is False
        assert first["posting_text"] == "Own posting text"
        assert bullet_texts(studio, first["id"]) == ["Built an **offline** app that writes structured notes."]
        assert len(studio.conn.execute("PRAGMA foreign_key_check").fetchall()) == 0
    assert exported.read_bytes() == b"%PDF exported by 0.2.0"  # no files move


def test_an_interrupted_migration_leaves_the_0_2_0_database_as_it_was(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "Student Workspace"
    initialize_workspace(root)
    old, broken = tmp_path / "old", tmp_path / "broken"
    for folder in (old, broken):
        folder.mkdir()
        for number in ("0001_studio", "0002_pinned_versions"):
            (folder / f"{number}.sql").write_bytes((db.MIGRATIONS / f"{number}.sql").read_bytes())
    script = (db.MIGRATIONS / "0003_resume_drive.sql").read_text(encoding="utf-8")
    (broken / "0003_resume_drive.sql").write_text(script + "\nSELECT * FROM missing;\n", encoding="utf-8")
    with monkeypatch.context() as patch:
        patch.setattr(db, "MIGRATIONS", old)
        with Studio(root) as studio:
            version = old_resume(studio, "applications/acme")
        patch.setattr(db, "MIGRATIONS", broken)
        with pytest.raises(sqlite3.OperationalError, match="missing"):
            db.connect(root, upgrade=True)
        patch.setattr(db, "MIGRATIONS", old)
        with Studio(root) as studio:
            row = studio.conn.execute("SELECT application_folder FROM resumes").fetchone()
            assert row[0] == "applications/acme"
    db.connect(root, upgrade=True).close()
    with Studio(root) as studio:
        assert studio.version(version)["resume_name"] == "acme"


def test_a_database_newer_than_the_app_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "Student Workspace"
    initialize_workspace(root)
    with Studio(root) as studio, studio.conn:
        studio.conn.execute("INSERT INTO schema_migrations VALUES (9999, 't')")
    with pytest.raises(WorkspaceStateError, match="newer version"):
        db.connect(root, upgrade=True)


def test_foreign_keys_are_enforced(studio: Studio) -> None:
    with pytest.raises(sqlite3.IntegrityError), studio.conn:
        studio.conn.execute(
            "INSERT INTO bullets (id, entry_id, text, created_at, updated_at)"
            " VALUES ('bul_x', 'ent_missing', 't', 'n', 'n')"
        )


# ---------- store ----------


def test_version_name_and_reading_back(studio: Studio) -> None:
    ids = build(studio)
    version = studio.version(ids["version"])
    assert version["name"] == "resume-2026-11-22"
    assert [s["title"] for s in version["sections"]] == ["Education", "Projects"]
    assert bullet_texts(studio, ids["version"])[0].startswith("Built an **offline**")


def test_reorder_hide_and_edit_stay_in_this_version(studio: Studio) -> None:
    ids = build(studio)
    v = ids["version"]
    studio.move(v, "bullet", ids["b3"], 0)
    studio.set_hidden(v, "bullet", ids["b2"], True)
    studio.edit_bullet(v, ids["b1"], "Built an offline app.")
    assert bullet_texts(studio, v) == [
        "Collected 40 labeled photos for a vision pilot.",
        "Built an offline app.",
    ]
    assert [b["id"] for b in studio.render_data(v)["sections"][1]["entries"][0]["bullets"]] == [
        ids["b3"],
        ids["b1"],
    ]
    # The library keeps the original wording until it's saved.
    library = {b["id"]: b["text"] for e in studio.library() for b in e["bullets"]}
    assert library[ids["b1"]].startswith("Built an **offline**")
    studio.save_bullet_to_library(v, ids["b1"])
    library = {b["id"]: b["text"] for e in studio.library() for b in e["bullets"]}
    assert library[ids["b1"]] == "Built an offline app."


def test_sections_and_entries_reorder_and_hide(studio: Studio) -> None:
    ids = build(studio)
    v = ids["version"]
    studio.move(v, "section", ids["proj"], 0)
    studio.set_hidden(v, "entry", ids["school"], True)
    data = studio.render_data(v)
    assert [s["title"] for s in data["sections"]] == ["Projects"]  # Education has no visible entries
    with pytest.raises(StudioError):
        studio.set_hidden(v, "entry", "ent_missing", True)


def test_variants_are_picked_per_version(studio: Studio) -> None:
    ids = build(studio)
    v = ids["version"]
    variant = studio.add_variant(ids["b2"], "Benchmarked nine models.")
    assert studio.add_variant(ids["b2"], "Benchmarked nine models.") == variant  # no duplicates
    studio.choose_variant(v, ids["b2"], variant)
    assert "Benchmarked nine models." in bullet_texts(studio, v)
    other = studio.new_version(v, day=DAY)
    studio.choose_variant(other, ids["b2"], None)
    assert "Benchmarked nine models." in bullet_texts(studio, v)
    assert "Benchmarked nine models." not in bullet_texts(studio, other)


def test_new_version_copies_everything_under_a_new_name(studio: Studio) -> None:
    ids = build(studio)
    v = ids["version"]
    studio.set_hidden(v, "bullet", ids["b3"], True)
    studio.set_template(v, "classic")
    other = studio.new_version(v, day=DAY)
    copy = studio.version(other)
    assert copy["name"] == "resume-2026-11-22-2" and copy["template"] == "classic"

    def without_section_ids(version_id: str) -> list[dict]:
        return [{k: s[k] for k in s if k != "id"} for s in studio.render_data(version_id)["sections"]]

    assert without_section_ids(other) == without_section_ids(v)  # new section ids, same content
    studio.rename_version(other, "  Robotics ")
    assert studio.version(other)["name"] == "Robotics"
    with pytest.raises(StudioError, match="already has a version named Robotics"):
        studio.rename_version(v, "Robotics")
    studio.delete_version(other)
    with pytest.raises(StudioError, match="at least one version"):
        studio.delete_version(v)


def test_a_version_can_be_named_for_what_it_is_for(studio: Studio) -> None:
    v = build(studio)["version"]
    first, second = (studio.new_version(v, purpose="Acme / Data\n Intern") for _ in range(2))
    assert studio.version(first)["name"] == "Acme / Data Intern"
    assert studio.version(second)["name"] == "Acme / Data Intern (2)"
    assert len(studio.render_data(first)["date"]) == 10
    assert "/" not in export.file_name(studio, first, "pdf")


@pytest.mark.parametrize(
    ("call", "message"),
    [
        (lambda s, ids: s.edit_bullet(ids["version"], ids["b1"], "   "), "can't be empty"),
        (lambda s, ids: s.add_bullet(ids["version"], ids["project"], "x" * 2001), "longer than"),
        (lambda s, ids: s.update_entry(ids["project"], url="javascript:alert(1)"), "must start with"),
        (lambda s, ids: s.set_settings(ids["version"], {"font_size": 40}), "font_size"),
        (lambda s, ids: s.set_settings(ids["version"], {"colour": 1}), "unknown settings"),
        (lambda s, ids: s.set_template(ids["version"], "fancy"), "template must be"),
        (lambda s, ids: s.create_resume("  ", header=HEADER), "can't be empty"),
        (lambda s, ids: s.rename(ids["resume"], "x" * 121), "longer than"),
        (lambda s, ids: s.set_archived("res_missing", True), "not found"),
        (lambda s, ids: s.edit_bullet(ids["version"], "bul_missing", "x"), "not found"),
    ],
)
def test_invalid_changes_are_refused(studio: Studio, call, message: str) -> None:
    ids = build(studio)
    with pytest.raises(StudioError, match=message):
        call(studio, ids)


def test_settings_merge_and_stay_in_bounds(studio: Studio) -> None:
    ids = build(studio)
    studio.set_settings(ids["version"], {"font_size": 10, "spacing": 0.8})
    assert studio.version(ids["version"])["settings"] == {"font_size": 10.0, "spacing": 0.8, "margin": 0.5}


# ---------- markup ----------


def test_markup_segments_and_typography() -> None:
    assert [s["bold"] for s in segments("a **b** c")] == [False, True, False]
    assert segments("[site](https://example.com)")[0]["url"] == "https://example.com"
    assert segments("[bad](javascript:alert(1))")[0]["url"] is None
    assert plain("2 * 3 * 4") == "2 * 3 * 4"
    assert plain(r"\*\*literal\*\*") == "**literal**"
    assert smarten('"Hi," it\'s 2024 -- 2026') == "“Hi,” it’s 2024 – 2026"


# ---------- rendering ----------


@pytest.mark.parametrize("template", TEMPLATES)
def test_every_template_renders_positions_and_exports_identically(
    studio: Studio, renderer: Renderer, template: str
) -> None:
    ids = build(studio)
    data = studio.render_data(ids["version"])
    out = renderer.render(data, template)
    assert out.pages == 1 and 0 < out.fill < 1 and out.warnings == []
    assert {ids["b1"], ids["b2"], ids["b3"], ids["school"], ids["project"]} <= set(out.boxes)
    tops = [out.boxes[ids[b]]["top"] for b in ("b1", "b2", "b3")]
    assert tops == sorted(tops)
    assert compile_source(export_source(data, template)) == out.pdf


def test_user_text_never_runs_as_typst_but_raw_override_does(studio: Studio, renderer: Renderer) -> None:
    ids = build(studio)
    v = ids["version"]
    studio.edit_bullet(v, ids["b1"], 'Typst stays literal: #panic("x") $x^2$ <label> @ref // not a comment')
    studio.set_raw(v, ids["b2"], "Raw *Typst* with #text(fill: red)[color]")
    out = renderer.render(studio.render_data(v), "jake")
    text = " ".join(PdfReader(io.BytesIO(out.pdf)).pages[0].extract_text().split())
    assert "#panic(“x”) $x^2$ <label> @ref // not a comment" in text
    assert "Raw Typst with color" in text


def test_fill_grows_and_overflow_is_two_pages(studio: Studio, renderer: Renderer) -> None:
    ids = build(studio)
    v = ids["version"]
    before = renderer.render(studio.render_data(v), "jake").fill
    studio.add_bullet(v, ids["project"], "One more line of content for the fill meter.")
    assert renderer.render(studio.render_data(v), "jake").fill > before
    for i in range(40):
        studio.add_bullet(v, ids["project"], f"Filler bullet number {i} to push the resume past one page.")
    assert renderer.render(studio.render_data(v), "jake").pages == 2


def test_settings_change_the_layout(studio: Studio, renderer: Renderer) -> None:
    ids = build(studio)
    v = ids["version"]
    base = renderer.render(studio.render_data(v), "jake").fill
    studio.set_settings(v, {"font_size": 11.5, "spacing": 1.4})
    assert renderer.render(studio.render_data(v), "jake").fill > base


# ---------- export ----------


def test_a_download_is_its_source_compiled_and_is_not_tracked(studio: Studio, tmp_path: Path) -> None:
    ids = build(studio)
    v = ids["version"]
    source = export.build(studio, v, "typ").decode("utf-8")
    assert compile_source(source) == export.build(studio, v, "pdf")
    assert export.file_name(studio, v, "pdf") == "Acme resume-2026-11-22.pdf"
    before = studio.version(v)
    path = export.write_file(studio, v, tmp_path / "out.typ")
    path.write_text("edited by hand", encoding="utf-8")
    assert studio.version(v) == before


def test_export_refuses_to_overwrite_and_odd_paths(studio: Studio, tmp_path: Path) -> None:
    v = build(studio)["version"]
    target = tmp_path / "resume.pdf"
    target.write_bytes(b"%PDF handmade")
    with pytest.raises(StudioError, match="already exists"):
        export.write_file(studio, v, target)
    assert target.read_bytes() == b"%PDF handmade"
    with pytest.raises(StudioError, match=".pdf or .typ"):
        export.write_file(studio, v, tmp_path / "resume.docx")
    with pytest.raises(StudioError, match="doesn't exist"):
        export.write_file(studio, v, tmp_path / "missing" / "resume.pdf")
    assert list(tmp_path.glob(".resume*")) == []


def test_a_failed_compile_leaves_no_file(studio: Studio, tmp_path: Path) -> None:
    ids = build(studio)
    studio.set_raw(ids["version"], ids["b1"], "#nonexistent-function()")
    with pytest.raises(StudioError, match="typesetting failed"):
        export.write_file(studio, ids["version"], tmp_path / "resume.pdf")
    assert not (tmp_path / "resume.pdf").exists()


def test_a_resume_name_that_is_taken_gets_a_number(studio: Studio) -> None:
    for _ in range(3):
        studio.create_resume("Hardware", header=HEADER)
    assert {resume["name"] for resume in studio.resumes()} == {"Hardware", "Hardware 2", "Hardware 3"}


def test_resumes_are_renamed_and_archived_without_touching_their_versions(studio: Studio) -> None:
    ids = build(studio)
    before = studio.version(ids["version"])
    other, _version = studio.create_resume("Globex", header=HEADER)
    with pytest.raises(StudioError, match="already have a résumé named Globex"):
        studio.rename(ids["resume"], "Globex")
    studio.rename(ids["resume"], "Hardware")
    studio.set_archived(ids["resume"], True)
    after = studio.version(ids["version"])
    assert (after["resume_name"], after["archived"]) == ("Hardware", True)
    assert after["sections"] == before["sections"] and after["updated_at"] == before["updated_at"]
    assert [r["archived"] for r in studio.resumes() if r["id"] == other] == [False]


# ---------- import ----------


def test_import_jake_style_resume(studio: Studio) -> None:
    parsed = importer.parse_resume((FIXTURES / "jake-resume.tex").read_text(encoding="utf-8"))
    assert parsed["name"] == "Alex Rivera"
    assert parsed["contact"][1] == {"text": "alex@example.edu", "url": "mailto:alex@example.edu"}
    assert [s["title"] for s in parsed["sections"]] == ["Education", "Projects", "Leadership"]
    school, highschool = parsed["sections"][0]["entries"]
    assert school["location"] == "Los Angeles, CA" and school["dates"] == "Expected Jun. 2030"
    assert school["subtitle"] == "B.S. in Electrical Engineering"
    assert school["note"] == "Selected coursework | Linear Algebra, Python"
    assert highschool["details"] == "Valedictorian | 12 AP exams" and highschool["dates"] == "Jun. 2026"
    project = parsed["sections"][1]["entries"][0]
    assert (
        project["title"] == "Offline Note Taker" and project["url"] == "https://github.com/example-alex/notes"
    )
    assert project["tech"] == "Python, ONNX Runtime" and project["dates"] == "2026 -- Present"
    assert project["bullets"][0].endswith("writes **structured notes**.")
    assert (
        project["bullets"][1]
        == "Compared nine local models; the default reached 3.1% word error versus 5.6% for the baseline."
    )
    club = parsed["sections"][2]["entries"][0]
    assert club["dates"] == "2024 -- 2026" and club["location"] == "Springfield, CA"
    assert " 100+ students" in club["bullets"][0]
    assert (
        club["bullets"][1]
        == "Raised $500+ annually & sourced snacks from local businesses; it's a tradition."
    )
    assert parsed["skills"] == [
        {"label": "Languages", "value": "Python, C++, SQL"},
        {"label": "Tools & Frameworks", "value": "PyTorch, Git"},
    ]


def test_import_original_jake_layout(studio: Studio) -> None:
    parsed = importer.parse_resume((FIXTURES / "original-jake.tex").read_text(encoding="utf-8"))
    assert parsed["name"] == "Sam Lee"
    assert [c["text"] for c in parsed["contact"]] == [
        "123-456-7890",
        "sam@example.com",
        "github.com/example-sam",
    ]
    job = parsed["sections"][0]["entries"][0]
    assert job["title"] == "Undergraduate Research Assistant" and job["dates"] == "June 2025 -- Present"
    assert job["location"] == "College Station, TX" and job["subtitle"] == "Example University"
    assert parsed["sections"][1]["entries"][0]["tech"] == "Python, Flask, React"
    assert parsed["skills"][0] == {"label": "Languages", "value": "Java, Python, C/C++, SQL"}


def test_imported_resume_renders_and_reuses_the_library(studio: Studio, renderer: Renderer) -> None:
    tex = (FIXTURES / "jake-resume.tex").read_text(encoding="utf-8")
    first = importer.import_resume(studio, "Acme", tex, day=DAY)
    second = importer.import_resume(studio, "Globex", tex, day=DAY)
    assert first["entries_created"] == 4 and second["entries_created"] == 0 and second["entries_reused"] == 4
    assert len([b for e in studio.library() for b in e["bullets"]]) == 4  # bullets shared, not duplicated
    data = studio.render_data(first["version_id"])
    out = renderer.render(data, "jake")
    report = ats.parse_check(out.pdf, data, margin_in=0.5)
    assert report["result"] == "ok", report["findings"]


def test_evidence_matrix_rows_become_notes(studio: Studio) -> None:
    matrix = studio.root / "matrix.md"
    matrix.write_text(
        "| Claim | Evidence | Scope |\n| --- | --- | --- |\n"
        "| Nine models compared | [Benchmark](https://example.com/b) | One talk only |\n"
        "| Club fundraising | Club record | Gross funds |\n",
        encoding="utf-8",
    )
    ids = importer.import_evidence_matrix(studio, matrix)
    notes = studio.evidence()
    assert len(ids) == 2 and notes[1]["title"] == "Nine models compared"
    assert "Benchmark (https://example.com/b)" in notes[1]["body"]
    assert importer.import_evidence_matrix(studio, matrix) == ids  # re-import updates, doesn't duplicate


def test_links_can_be_typed_without_https_or_mailto(studio: Studio) -> None:
    version = build(studio)["version"]
    typed = [
        {"text": "Email", "url": "alex@example.edu"},
        {"text": "GitHub", "url": "github.com/example-alex"},
        {"text": "Site", "url": "https://example.edu"},
    ]
    studio.set_header(version, {"name": "Alex Rivera", "contact": typed})
    assert [item["url"] for item in studio.version(version)["header"]["contact"]] == [
        "mailto:alex@example.edu",
        "https://github.com/example-alex",
        "https://example.edu",
    ]
    with pytest.raises(StudioError, match="must start with"):
        studio.set_header(version, {"name": "Alex Rivera", "contact": [{"text": "x", "url": "not a link"}]})


def test_evidence_links_show_on_bullets(studio: Studio) -> None:
    ids = build(studio)
    note = studio.add_evidence("Benchmark record", "One talk; 3.1% vs 5.6%.")
    studio.link_evidence(note, "bullet", ids["b2"])
    bullet = studio.version(ids["version"])["sections"][1]["entries"][0]["bullets"][1]
    assert [n["title"] for n in bullet["evidence"]] == ["Benchmark record"]
    studio.link_evidence(note, "bullet", ids["b2"], linked=False)
    assert studio.version(ids["version"])["sections"][1]["entries"][0]["bullets"][1]["evidence"] == []


# ---------- screening checks ----------


def test_a_line_that_breaks_at_a_hyphen_reads_back(studio: Studio, renderer: Renderer) -> None:
    ids = build(studio)
    studio.add_bullet(ids["version"], ids["project"], "Built a " + "button-and-knob-controlled-" * 9 + "fade")
    data = studio.render_data(ids["version"])
    report = ats.parse_check(renderer.render(data, "jake").pdf, data, margin_in=0.5)
    assert re.search(r"-[ ]*\n", report["extracted_text"])
    assert not [f for f in report["findings"] if f["code"] == "missing-text" and f["level"] == "error"]


def test_parse_check_flags_problems(studio: Studio, renderer: Renderer) -> None:
    ids = build(studio)
    v = ids["version"]
    studio.add_section(v, "My Journey", "other")
    studio.add_bullet(v, ids["project"], "A" * 220)
    data = studio.render_data(v)
    report = ats.parse_check(renderer.render(data, "jake").pdf, data, margin_in=0.5)
    codes = {f["code"]: f["level"] for f in report["findings"]}
    assert codes["margins"] == "error" and report["result"] == "error"


def test_keyword_coverage_marks_missing_terms_and_evidence(studio: Studio) -> None:
    posting = (
        "We build Python services on Kubernetes. Interns write Python and SQL, use Kubernetes daily, "
        "and work on data pipelines. Experience with data pipelines is a plus."
    )
    resume = "Built Python tools with SQL storage."
    evidence = [{"id": "ev_1", "title": "Cluster work", "body": "Deployed jobs on Kubernetes"}]
    result = ats.keyword_coverage(posting, resume, evidence)
    terms = {row["term"].lower(): row for row in result["terms"]}
    assert terms["python"]["covered"] and terms["sql"]["covered"]
    assert not terms["kubernetes"]["covered"] and terms["kubernetes"]["evidence"][0]["id"] == "ev_1"
    assert "data pipelines" in terms and not terms["data pipelines"]["covered"]
    assert ats.keyword_coverage("", resume) == {"terms": [], "covered": 0, "missing": 0}


# ---------- AI handoff ----------


def answer(studio: Studio, request_path: str, variants: list[dict[str, object]]) -> None:
    folder = studio.root / request_path
    (folder / "drafts" / "variants.json").write_text(
        json.dumps({"schema_version": "1.0", "variants": variants}), encoding="utf-8"
    )
    (folder / "response.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "request_id": folder.name,
                "status": "drafted",
                "artifacts": [{"path": "drafts/variants.json", "kind": "draft"}],
                "source_refs": [],
                "notes": "",
                "custom": {},
            }
        ),
        encoding="utf-8",
    )


def test_ask_ai_round_trip(studio: Studio) -> None:
    ids = build(studio)
    v = ids["version"]
    note = studio.add_evidence("Benchmark notes", "Nine models, one talk, WER 3.1% vs 5.6%")
    studio.link_evidence(note, "bullet", ids["b2"])
    request = handoff.ask_ai(studio, v, ids["proj"], "Make the benchmark bullet more specific")
    target = json.loads((studio.root / request["request_path"] / "target.json").read_text(encoding="utf-8"))
    assert target["kind"] == "studio-section"
    bullets = target["entries"][0]["bullets"]
    assert [b["bullet_id"] for b in bullets] == [ids["b1"], ids["b2"], ids["b3"]]
    assert bullets[1]["evidence"] == [
        {"id": note, "title": "Benchmark notes", "body": "Nine models, one talk, WER 3.1% vs 5.6%"}
    ]
    with pytest.raises(StudioError, match="isn't answered yet"):
        review.wording_review(studio, request["request_path"])
    assert handoff.requests_for(studio, v)[0]["status"] == "awaiting-response"

    answer(
        studio,
        request["request_path"],
        [
            {
                "bullet_id": ids["b2"],
                "text": "Benchmarked nine models on one talk: 3.1% vs 5.6% word error.",
                "evidence": [note],
            },
            {
                "bullet_id": ids["b1"],
                "text": "Built an offline app for structured notes.",
                "evidence": ["ev_made_up"],
            },
            {"bullet_id": ids["b3"], "text": "Labeled 40 photos."},
            {"bullet_id": "bul_not_in_this_section", "text": "ignored"},
        ],
    )
    shown = review.wording_review(studio, request["request_path"])
    rows = shown["rows"]
    assert shown["pages_now"] == 1 and "problem" in rows[3]
    first, second, third = rows[:3]
    # Nothing is saved before review.
    assert all(not b["variants"] for b in studio.version(v)["sections"][1]["entries"][0]["bullets"])
    assert first["evidence"][0]["id"] == note and not first["unknown_evidence"] and not first["no_evidence"]
    assert second["unknown_evidence"] == ["ev_made_up"] and third["no_evidence"]
    assert first["pages_if_used"] == 1 and not first["conflict"]
    assert {"change": "added", "text": "Benchmarked"} in first["diff"]
    assert any(part["change"] == "removed" for part in first["diff"])

    # Use saves and selects it; Keep saves it for later; Reject adds nothing.
    review.choose(studio, request["request_path"], first["key"], "use")
    review.choose(studio, request["request_path"], second["key"], "keep")
    review.choose(studio, request["request_path"], third["key"], "reject")
    bullets = studio.version(v)["sections"][1]["entries"][0]["bullets"]
    assert (
        bullets[1]["text"] == first["proposed"]
        and bullets[1]["variants"][0]["request_id"] == request["request_id"]
    )
    assert bullets[0]["text"].startswith("Built an **offline**") and [
        x["text"] for x in bullets[0]["variants"]
    ] == [second["proposed"]]
    assert bullets[2]["variants"] == []
    decisions = json.loads(
        (studio.root / request["request_path"] / "review.json").read_text(encoding="utf-8")
    )
    assert {row["choice"] for row in decisions["decisions"].values()} == {"use", "keep", "reject"}
    assert (studio.root / request["request_path"] / "response.json").is_file()
    assert handoff.requests_for(studio, v)[0]["imported_variants"] == 2

    # Choices are remembered and can be changed: Reject after Use puts the old wording back.
    again = review.wording_review(studio, request["request_path"])
    assert again["rows"][0]["decision"]["choice"] == "use"
    review.choose(studio, request["request_path"], first["key"], "reject")
    bullets = studio.version(v)["sections"][1]["entries"][0]["bullets"]
    assert bullets[1]["text"].startswith("Compared nine models") and bullets[1]["variants"] == []

    # A bullet edited after the request shows both wordings and is flagged.
    studio.edit_bullet(v, ids["b3"], "Collected and labeled 40 photos.")
    row = review.wording_review(studio, request["request_path"])["rows"][2]
    assert (
        row["conflict"]
        and row["based_on"].startswith("Collected 40")
        and row["current"].startswith("Collected and")
    )
    with pytest.raises(StudioError, match="choose one of"):
        review.choose(studio, request["request_path"], first["key"], "maybe")


def test_wording_review_flags_a_suggestion_that_adds_a_page(studio: Studio) -> None:
    ids = build(studio)
    v = ids["version"]
    request = handoff.ask_ai(studio, v, ids["proj"], "Longer")
    answer(studio, request["request_path"], [{"bullet_id": ids["b1"], "text": "Long wording. " * 900}])
    row = review.wording_review(studio, request["request_path"])["rows"][0]
    assert row["pages_if_used"] > 1


def test_cli_wording_review(studio: Studio, capsys: pytest.CaptureFixture[str]) -> None:
    ids = build(studio)
    request = handoff.ask_ai(studio, ids["version"], ids["proj"], "Tighten")
    answer(studio, request["request_path"], [{"bullet_id": ids["b1"], "text": "Built an offline notes app."}])
    root, path = str(studio.root), request["request_path"]
    assert cli_main(["--json", "resume", "review", root, path]) == 0
    key = json.loads(capsys.readouterr().out)["rows"][0]["key"]
    assert "no evidence cited" in (
        cli_main(["resume", "review", root, path]) == 0 and capsys.readouterr().out
    )
    assert cli_main(["resume", "choose", root, path, key, "use"]) == 0
    assert bullet_texts(studio, ids["version"])[0] == "Built an offline notes app."


# ---------- command line ----------


def test_cli_import_show_export_check(studio: Studio, capsys: pytest.CaptureFixture[str]) -> None:
    root = str(studio.root)
    tex = str(FIXTURES / "jake-resume.tex")
    assert cli_main(["--json", "resume", "import-tex", root, "Acme", tex]) == 0
    version_id = json.loads(capsys.readouterr().out)["version_id"]
    assert cli_main(["resume", "show", root, version_id]) == 0
    assert "Offline Note Taker" in capsys.readouterr().out
    target = studio.root.parent / "sent.pdf"
    assert cli_main(["resume", "export", root, version_id, str(target)]) == 0
    assert target.read_bytes().startswith(b"%PDF")
    assert cli_main(["resume", "export", root, version_id, str(target)]) == 1
    assert cli_main(["resume", "export", root, version_id, str(target), "--replace"]) == 0
    assert cli_main(["resume", "check", root, version_id]) == 0
    assert cli_main(["resume", "show", root, "ver_missing"]) == 1
