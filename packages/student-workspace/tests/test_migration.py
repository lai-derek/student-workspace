"""Data versions, the migration step, the command-line gate and refusing newer data."""

import hashlib
import json
import sqlite3
import zipfile
from pathlib import Path

import pytest
from tests import test_practice_notes, test_submissions

from student_workspace import __version__, applications, migration, practice_notes, workspace_data
from student_workspace.cli import main
from student_workspace.migration import (
    MigrationFailed,
    MigrationNeeded,
    MissingPackageError,
    NewerDataError,
    data_status,
    migrate_workspace,
    pending_migrations,
)
from student_workspace.state import STATE_DIR, WorkspaceStateError
from student_workspace.studio import db
from student_workspace.studio.store import Studio
from student_workspace.tools import app_packages, data_module, data_version, register_app_packages
from student_workspace.workspace import initialize_workspace

FROZEN = Path(__file__).parent / "fixtures" / "data-versions"


def workspace(tmp_path: Path) -> Path:
    root = tmp_path / "Student Workspace"
    initialize_workspace(root, agent_instructions=False)
    register_app_packages(root)
    return root


def hashes(root: Path) -> dict[str, str]:
    """Every file's SHA-256; a database's is of its contents, since SQLite rewrites pages freely."""
    skip = (f"{STATE_DIR}/backups/", f"{STATE_DIR}/cache/", f"{STATE_DIR}/checkpoint.json")
    result = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        if not path.is_file() or relative.startswith(skip) or relative.endswith(("-wal", "-shm")):
            continue
        if path.suffix == ".sqlite3":
            with sqlite3.connect(path) as conn:
                data = "\n".join(conn.iterdump()).encode()
            conn.close()
        else:
            data = path.read_bytes()
        result[relative] = hashlib.sha256(data).hexdigest()
    return result


@pytest.fixture
def later_studio(tmp_path, monkeypatch):
    """A later app version whose résumé database gains one migration."""
    folder = tmp_path / "later-migrations"
    folder.mkdir()
    for path in db.MIGRATIONS.glob("*.sql"):
        (folder / path.name).write_bytes(path.read_bytes())
    later = folder / f"{len(db.migration_names()) + 1:04d}_later.sql"
    later.write_text("ALTER TABLE resumes ADD COLUMN later_note TEXT;\n", encoding="utf-8")

    def use() -> Path:
        monkeypatch.setattr(db, "MIGRATIONS", folder)
        return later

    return use


def test_each_data_version_is_the_length_of_its_migration_list():
    from academic_planning.scheduling import VERSION
    from opportunity_discovery import db as collection_db
    from opportunity_discovery import workspace_data as discovery_data

    sql = sorted(path.name for path in db.MIGRATIONS.glob("[0-9][0-9][0-9][0-9]_*.sql"))
    assert workspace_data.migrations() == [f"studio/{name}" for name in sql]
    assert data_version("student-workspace") == len(sql)
    collection = sorted(
        f"collection/{path.name}"
        for path in (Path(collection_db.__file__).parent / "migrations").glob("*.sql")
        if path.name[:4].isdigit()
    )
    discovery_migrations = [
        *collection[:10],
        "outreach/0001_manual_records",
        *collection[10:],
        "outreach/0002_company_watch",
    ]
    assert discovery_data.migrations() == discovery_migrations
    assert data_version("opportunity-discovery") == len(discovery_migrations)
    assert data_version("academic-planning") == VERSION
    for name in app_packages():
        assert data_module(name) is not None, f"{name} declares no data module"


def test_a_new_workspace_records_current_versions_and_needs_nothing(tmp_path):
    root = workspace(tmp_path)
    tools = json.loads((root / STATE_DIR / "workspace.json").read_text())["tools"]
    assert {tool["name"]: tool["data_version"] for tool in tools} == {
        name: data_version(name) for name in app_packages()
    }
    assert pending_migrations(root) == []
    assert migrate_workspace(root) == {"migrated": [], "backup": None, "preexisting_problems": []}
    assert not (root / STATE_DIR / "backups").exists()  # no data change, no backup


def test_older_data_is_backed_up_migrated_and_recorded(tmp_path, later_studio):
    root = workspace(tmp_path)
    with Studio(root) as studio:
        resume, _version = studio.create_resume("Synthetic resume", header={"name": "Sam Example"})
    later_studio()
    assert pending_migrations(root) == ["student-workspace"]
    with pytest.raises(WorkspaceStateError, match="needs updating"):
        Studio(root)  # opening the database doesn't upgrade it
    with pytest.raises(MigrationNeeded):
        migration.require_current_data(root)
    assert main(["context", str(root)]) == 1
    assert main(["check", str(root)]) == 2  # pending migrations are stale, not errors
    before = hashes(root)

    assert main(["migrate", str(root)]) == 0

    metadata = json.loads((root / STATE_DIR / "workspace.json").read_text())
    backup = root / metadata["migration_backup"]
    assert backup.is_file() and backup.name.startswith("pre-migration-")
    with zipfile.ZipFile(backup) as saved:
        listed = json.loads(saved.read(".student-workspace-backup.json"))["files"]
    assert {entry["path"]: entry["sha256"] for entry in listed}.items() >= {
        key: value for key, value in before.items() if not key.endswith(".sqlite3")
    }.items()
    assert metadata["tools"][0]["data_version"] == data_version("student-workspace")
    with Studio(root) as studio:
        columns = {row[1] for row in studio.conn.execute("PRAGMA table_info(resumes)")}
        assert "later_note" in columns and studio.resumes()[0]["id"] == resume
    assert main(["context", str(root)]) == 0
    assert main(["check", str(root)]) == 0


def test_a_failed_migration_restores_the_backup(tmp_path, later_studio, monkeypatch):
    root = workspace(tmp_path)
    with Studio(root) as studio:
        studio.create_resume("Synthetic resume", header={"name": "Sam Example"})
    (root / "knowledge" / "PROFILE.md").write_text("# Synthetic profile\n", encoding="utf-8")
    later = later_studio()
    later.write_text("ALTER TABLE resumes ADD COLUMN later_note TEXT;\nSELECT * FROM missing;\n")
    before = hashes(root)

    with pytest.raises(MigrationFailed, match="restored from .student-workspace/backups/pre-migration-"):
        migrate_workspace(root)

    assert hashes(root) == before
    assert pending_migrations(root) == ["student-workspace"]
    assert not list((root / STATE_DIR / "backups").glob("failed-migration-*"))


def test_a_new_check_error_rolls_back_but_an_existing_one_does_not(tmp_path, later_studio, monkeypatch):
    root = workspace(tmp_path)
    later_studio()
    real_errors = migration.check_errors
    synthetic = ("workspace", "[error] synthetic: <path> broke")
    calls = []

    def new_error_after_migrating(target):
        calls.append(target)
        found = real_errors(target)
        if len(calls) == 2:
            found[synthetic] += 1
        return found

    monkeypatch.setattr(migration, "check_errors", new_error_after_migrating)
    with pytest.raises(MigrationFailed, match="synthetic"):
        migrate_workspace(root)
    assert pending_migrations(root) == ["student-workspace"]

    def existing_error(target):
        found = real_errors(target)
        found[synthetic] += 1
        return found

    monkeypatch.setattr(migration, "check_errors", existing_error)
    result = migrate_workspace(root)
    assert result["migrated"] == ["student-workspace"]
    assert result["preexisting_problems"] == ["workspace: [error] synthetic: <path> broke"]


def test_folder_paths_are_left_out_when_check_errors_are_compared(tmp_path):
    root = tmp_path / "W"
    assert (
        migration._without_paths(f"bad file {root}\\knowledge\\x.md", root)
        == "bad file <workspace>\\knowledge\\x.md"
    )
    assert migration._without_paths(r"missing C:\Users\someone\x.txt now", root) == "missing <path> now"


def test_only_three_migration_backups_are_kept(tmp_path, later_studio):
    root = workspace(tmp_path)
    backups = root / STATE_DIR / "backups"
    backups.mkdir()
    for stamp in ("20260101", "20260102", "20260103"):
        (backups / f"pre-migration-{stamp}T000000000000Z.zip").write_bytes(b"old")
    (backups / "my-own.zip").write_bytes(b"kept")
    later_studio()
    migrate_workspace(root)
    names = sorted(path.name for path in backups.iterdir())
    assert len([name for name in names if name.startswith("pre-migration-")]) == 3
    assert "pre-migration-20260101T000000000000Z.zip" not in names and "my-own.zip" in names


def test_newer_data_is_refused_and_names_the_version_and_backup(tmp_path):
    root = workspace(tmp_path)
    path = root / STATE_DIR / "workspace.json"
    metadata = json.loads(path.read_text())
    metadata["tools"][0]["data_version"] += 1
    metadata["app_version"] = "0.7.3"
    metadata["migration_backup"] = ".student-workspace/backups/pre-migration-x.zip"
    path.write_text(json.dumps(metadata))
    with pytest.raises(NewerDataError) as refused:
        migrate_workspace(root)
    assert refused.value.needed == "0.7.3"
    assert "Student Workspace 0.7.3 or later" in str(refused.value)
    assert refused.value.backup == ".student-workspace/backups/pre-migration-x.zip"
    assert main(["context", str(root)]) == 1
    assert main(["check", str(root)]) == 1


def test_a_missing_package_is_not_newer_data(tmp_path):
    root = workspace(tmp_path)
    path = root / STATE_DIR / "workspace.json"
    metadata = json.loads(path.read_text())
    metadata["tools"].append({**metadata["tools"][-1], "name": "retired-tool", "data_version": 1})
    path.write_text(json.dumps(metadata))
    with pytest.raises(MissingPackageError, match="missing the retired-tool package"):
        migrate_workspace(root)
    assert main(["context", str(root)]) == 1
    # Data that really is newer is still refused as newer.
    metadata["tools"] = metadata["tools"][:-1]
    metadata["tools"][0]["data_version"] += 1
    path.write_text(json.dumps(metadata))
    with pytest.raises(NewerDataError):
        migrate_workspace(root)


def test_a_tool_with_no_data_migrations_is_not_missing(tmp_path):
    root = workspace(tmp_path)
    folder = tmp_path / "plain-tool"  # found through the synthetic_packages fixture
    folder.mkdir()
    (folder / "student-workspace-tool.json").write_text("{}", encoding="utf-8")
    path = root / STATE_DIR / "workspace.json"
    metadata = json.loads(path.read_text())
    metadata["tools"].append({"name": "plain-tool", "options": [], "data_version": 0})
    path.write_text(json.dumps(metadata))
    assert {"name": "plain-tool", "recorded": 0, "current": 0} in data_status(root)
    assert pending_migrations(root) == []


def test_the_tools_command_lines_follow_the_same_gate(tmp_path, later_studio, capsys):
    from academic_planning.cli import main as planning
    from opportunity_discovery.cli import main as opdisc

    root = workspace(tmp_path)
    later_studio()
    assert opdisc(["board", str(root)]) == 2
    assert "student-workspace migrate" in capsys.readouterr().err
    assert planning(["--workspace", str(root), "context"]) == 1
    assert "student-workspace migrate" in capsys.readouterr().err
    assert opdisc(["check", str(root)]) == 0


@pytest.mark.parametrize("frozen", sorted(FROZEN.glob("*.zip")), ids=lambda path: path.stem)
def test_a_frozen_workspace_from_every_released_data_version_migrates(tmp_path, frozen):
    """Each released version's synthetic workspace, as its app left it, migrates to this version."""
    root = tmp_path / "Student Workspace"
    with zipfile.ZipFile(frozen) as saved:
        saved.extractall(root)
    (root / ".student-workspace-backup.json").unlink()
    metadata_path = root / STATE_DIR / "workspace.json"
    metadata = json.loads(metadata_path.read_text())
    metadata["private_state_root"] = str(root.resolve())
    metadata_path.write_text(json.dumps(metadata))

    migrate_workspace(root)

    assert pending_migrations(root) == []
    assert main(["check", str(root)]) in (0, 2)  # 2: the synthetic collection is old
    with Studio(root) as studio:
        assert studio.resumes()
    with sqlite3.connect(root / db.DB_RELATIVE) as conn:
        applied = [row[0] for row in conn.execute("SELECT version FROM schema_migrations ORDER BY version")]
    assert len(applied) == data_version("student-workspace")


def test_released_data_versions_have_frozen_workspaces():
    """A release that changes data adds its frozen workspace here, and none is ever deleted."""
    frozen = sorted(path.stem for path in FROZEN.glob("*.zip"))
    assert {"0.6.0", "0.7.1", "0.7.2", "0.7.3"}.issubset(frozen)


def test_upgrade_from_0_7_0_retains_applications_and_interview_practice_notes(tmp_path, monkeypatch):
    from opportunity_discovery import workspace_data as discovery_data

    root = workspace(tmp_path)
    app = applications.start_application(root, title="Synthetic Firmware Intern")
    application_id = app["application_id"]
    submission = test_practice_notes._external(root, app)
    submission_id = submission["submission_id"]
    session = test_submissions.client(root)
    route = test_submissions.recall_url(app, submission) + "/notes"
    target = test_practice_notes._target(
        session.get(route).json(), "PDF line 2 · Calibrated the filter circuit."
    )
    note = test_practice_notes._create(target)
    assert session.post(route, headers=test_submissions.WRITE, json=note).status_code == 200
    before_notes = practice_notes.list_notes(root, application_id, submission_id)
    assert before_notes["notes"][0]["text"] == note["text"]
    before_application = applications.find_application(root, application_id)
    notes_path = test_practice_notes.PRIVATE_PATH
    app_path = f"{app['path']}/application.json"
    before = {path: (root / path).read_bytes() for path in (notes_path, app_path)}

    metadata_path = root / STATE_DIR / "workspace.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    metadata["app_version"] = "0.7.0"
    discovery = next(tool for tool in metadata["tools"] if tool["name"] == "opportunity-discovery")
    discovery["data_version"] = 10
    metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
    assert pending_migrations(root) == ["opportunity-discovery"]

    result = migrate_workspace(root)
    assert result["migrated"] == ["opportunity-discovery"]
    assert pending_migrations(root) == []
    assert applications.find_application(root, application_id) == before_application
    assert practice_notes.list_notes(root, application_id, submission_id) == before_notes
    assert {path: (root / path).read_bytes() for path in before} == before

    with zipfile.ZipFile(root / result["backup"]) as backup:
        assert json.loads(backup.read(f"{STATE_DIR}/workspace.json"))["app_version"] == "0.7.0"
        assert {path: backup.read(path) for path in before} == before
    collection = discovery_data.migrations()[:10]
    monkeypatch.setattr(discovery_data, "migrations", lambda: collection)
    with pytest.raises(NewerDataError) as refused:
        pending_migrations(root)
    assert refused.value.needed == __version__
    assert refused.value.backup == result["backup"]


def test_frozen_outreach_survives_backup_restore_and_a_later_migration(tmp_path, monkeypatch):
    from opportunity_discovery import outreach
    from opportunity_discovery import workspace_data as discovery_data

    from student_workspace.recovery import backup_workspace, restore_workspace_backup

    root = workspace(tmp_path)
    restore_workspace_backup(root, FROZEN / "0.7.1.zip", pre_restore_path=tmp_path / "before.zip")
    [company] = outreach.load(root).companies
    [contact] = company.contacts
    assert contact.email == "avery@example.invalid"
    assert contact.draft.subject == "Firmware internship follow-up"
    assert [message.direction for message in company.history] == ["sent", "received"]
    assert company.status == "replied" and company.follow_up_on.isoformat() == "2027-01-22"
    [link] = company.links
    assert outreach.link_label(root, link).startswith("Synthetic Firmware Intern")
    path = f"{STATE_DIR}/opportunity-discovery/outreach.json"
    before = (root / path).read_bytes()
    backup = tmp_path / "with-outreach.zip"
    backup_workspace(root, backup, kind="full")
    outreach.save_draft(root, company.id, contact.id, outreach.Draft(subject="Temporary edit"))
    restore_workspace_backup(root, backup)
    assert (root / path).read_bytes() == before

    migrations = discovery_data.migrations()
    monkeypatch.setattr(discovery_data, "migrations", lambda: [*migrations, "outreach/synthetic-later"])
    result = migrate_workspace(root)
    assert result["migrated"] == ["student-workspace", "opportunity-discovery"]
    assert pending_migrations(root) == []
    assert (root / path).read_bytes() == before
    with zipfile.ZipFile(root / result["backup"]) as archive:
        assert archive.read(path) == before


def test_a_failed_migration_removes_files_it_created_and_keeps_the_rest(tmp_path, later_studio, monkeypatch):
    root = workspace(tmp_path)
    profile = root / "knowledge" / "PROFILE.md"
    profile.write_text("# Synthetic profile\n", encoding="utf-8")
    backups = root / STATE_DIR / "backups"
    backups.mkdir()
    (backups / "my-own.zip").write_bytes(b"kept")
    later_studio()
    before = hashes(root)

    def splits_a_record_then_fails(target: Path) -> None:
        (target / "knowledge" / "split-record.json").write_text("{}", encoding="utf-8")
        profile.write_text("# Changed by the migration\n", encoding="utf-8")
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr(workspace_data, "migrate", splits_a_record_then_fails)
    with pytest.raises(MigrationFailed, match="synthetic failure"):
        migrate_workspace(root)

    assert not (root / "knowledge" / "split-record.json").exists()
    assert profile.read_text(encoding="utf-8") == "# Synthetic profile\n"  # restored, not removed
    assert hashes(root) == before
    assert (backups / "my-own.zip").read_bytes() == b"kept"
    assert (root / STATE_DIR / "checkpoint.json").is_file()


def test_ctrl_c_during_a_migration_rolls_back(tmp_path, later_studio, monkeypatch):
    root = workspace(tmp_path)
    later_studio()
    before = hashes(root)

    def interrupted(target: Path) -> None:
        (target / "knowledge" / "half-done.json").write_text("{}", encoding="utf-8")
        raise KeyboardInterrupt

    monkeypatch.setattr(workspace_data, "migrate", interrupted)
    with pytest.raises(KeyboardInterrupt):
        migrate_workspace(root)
    assert hashes(root) == before
    assert pending_migrations(root) == ["student-workspace"]
    monkeypatch.undo()
    later_studio()
    assert migrate_workspace(root)["migrated"] == ["student-workspace"]  # and a later attempt works


def test_failed_attempts_are_pruned_but_the_named_backup_is_kept(tmp_path, later_studio, monkeypatch):
    root = workspace(tmp_path)
    with Studio(root) as studio:
        studio.create_resume("Synthetic resume", header={"name": "Sam Example"})
    backups = root / STATE_DIR / "backups"
    backups.mkdir()
    named = backups / "pre-migration-20260101T000000000000Z.zip"
    named.write_bytes(b"from the last good migration")
    path = root / STATE_DIR / "workspace.json"
    metadata = json.loads(path.read_text())
    metadata["migration_backup"] = named.relative_to(root).as_posix()
    path.write_text(json.dumps(metadata))
    later = later_studio()
    later.write_text("SELECT * FROM missing;\n", encoding="utf-8")
    for _attempt in range(5):
        with pytest.raises(MigrationFailed):
            migrate_workspace(root)
    kept = sorted(p.name for p in backups.glob("pre-migration-*.zip"))
    assert len(kept) == migration.KEEP_BACKUPS + 1
    assert named.name in kept


def test_upgrade_from_0_7_1_preserves_home_opt_out_and_existing_outreach(tmp_path):
    from opportunity_discovery import outreach
    from opportunity_discovery.home_settings import HomeSettings, save_settings, settings

    from student_workspace.recovery import restore_workspace_backup

    root = workspace(tmp_path)
    restore_workspace_backup(root, FROZEN / "0.7.1.zip", pre_restore_path=tmp_path / "before.zip")
    assert pending_migrations(root) == ["student-workspace", "opportunity-discovery"]
    assert settings(root).auto_evaluate
    previous = HomeSettings(auto_evaluate=False, daily_cap=6, shortlist_count=4, freshness="7d")
    save_settings(root, previous)
    [company] = outreach.load(root).companies
    assert not company.watched
    before = (root / STATE_DIR / "opportunity-discovery/outreach.json").read_bytes()

    result = migrate_workspace(root)
    assert result["migrated"] == ["student-workspace", "opportunity-discovery"]
    assert settings(root) == previous
    assert outreach.load(root).companies == [company]
    assert (root / STATE_DIR / "opportunity-discovery/outreach.json").read_bytes() == before
    with zipfile.ZipFile(root / result["backup"]) as archived:
        assert archived.read(f"{STATE_DIR}/opportunity-discovery/outreach.json") == before
        prefs = json.loads(archived.read(f"{STATE_DIR}/opportunity-discovery/home-settings.json"))
    assert prefs == previous.model_dump()
