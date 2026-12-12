import json
import sqlite3

import pytest
from student_workspace.state import WorkspaceStateError

from opportunity_discovery import db as dbm
from opportunity_discovery.db import connect, current_version, migrate


def test_migrations_apply_and_are_idempotent(tmp_path):
    db_path = tmp_path / "db.sqlite3"
    conn = connect(db_path)
    applied_first = migrate(conn)
    assert applied_first, "first migrate should apply migrations"
    assert current_version(conn) >= 1
    applied_second = migrate(conn)
    assert applied_second == []
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(opportunities)")}
    assert {
        "engagement_type",
        "career_stage",
        "required_degree",
        "preferred_degree",
        "experience_min_years",
        "experience_max_years",
        "routing_state",
        "profile_routes_json",
    } <= columns
    # tables exist and are stable across re-open
    tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for expected in (
        "sources",
        "source_checks",
        "collection_runs",
        "opportunities",
        "observations",
        "provenance",
        "opportunity_source_state",
        "aliases",
        "duplicate_decisions",
        "changes",
        "export_checkpoints",
        "raw_cache",
    ):
        assert expected in tables
    source_check_columns = {
        row["name"] for row in conn.execute("PRAGMA table_info(source_checks)").fetchall()
    }
    assert {"changed_records", "pages_fetched", "reported_total", "truncated"} <= source_check_columns
    conn.close()
    conn2 = connect(db_path)
    assert migrate(conn2) == []
    conn2.close()


def test_baseline_database_upgrades_through_migrations_0003_0004_and_0005(tmp_path, monkeypatch):
    migrations = dbm._available_migrations()
    assert [version for version, _, _ in migrations] == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
    conn = connect(tmp_path / "baseline-upgrade.sqlite3")

    monkeypatch.setattr(dbm, "_available_migrations", lambda: migrations[:2])
    assert migrate(conn) == [1, 2]
    assert current_version(conn) == 2

    monkeypatch.setattr(dbm, "_available_migrations", lambda: migrations[:4])
    with pytest.raises(WorkspaceStateError, match="needs updating"):
        migrate(conn)  # only the core's migration step upgrades an existing database
    assert migrate(conn, upgrade=True) == [3, 4]
    assert current_version(conn) == 4

    monkeypatch.setattr(dbm, "_available_migrations", lambda: migrations)
    assert migrate(conn, upgrade=True) == [5, 6, 7, 8, 9, 10]
    assert current_version(conn) == 10
    assert migrate(conn) == []

    monkeypatch.setattr(dbm, "_available_migrations", lambda: migrations[:9])
    with pytest.raises(WorkspaceStateError, match="newer version"):
        migrate(conn, upgrade=True)

    opportunity_columns = {row["name"] for row in conn.execute("PRAGMA table_info(opportunities)").fetchall()}
    assert {
        "program_family_id",
        "cycle_id",
        "application_state",
        "last_change_events_json",
        "engagement_type",
        "profile_routes_json",
    } <= opportunity_columns
    source_check_columns = {
        row["name"] for row in conn.execute("PRAGMA table_info(source_checks)").fetchall()
    }
    assert {"changed_records", "pages_fetched", "reported_total", "truncated"} <= source_check_columns
    assert conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='opportunity_source_state'"
    ).fetchone()
    conn.close()


def test_duplicate_url_lookup_uses_index(tmp_path):
    conn = connect(tmp_path / "plan.sqlite3")
    migrate(conn)
    plan = " ".join(
        row["detail"]
        for row in conn.execute(
            "EXPLAIN QUERY PLAN SELECT opportunity_id FROM opportunities WHERE canonical_url = ?",
            ("https://example.test/jobs/1",),
        )
    )
    assert "idx_opportunities_canonical_url" in plan
    conn.close()


def test_foreign_keys_enforced(tmp_path):
    conn = connect(tmp_path / "fk.sqlite3")
    migrate(conn)
    try:
        with __import__("pytest").raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO source_checks (source_id, run_id, checked_at, state)"
                " VALUES ('missing-source', NULL, '2026-01-01', 'healthy')"
            )
    finally:
        conn.close()


def test_migration_backfills_profile_routes_without_changing_identity(tmp_path):
    conn = connect(tmp_path / "backfill.sqlite3")
    migrate(conn)
    opportunity_id = "opp_stable_existing"
    conn.execute(
        "INSERT INTO opportunities (opportunity_id, identity_basis, title, canonical_url,"
        " employment_type, last_seen) VALUES (?, 'url', 'Firmware Intern', ?, 'internship', ?)",
        (opportunity_id, "https://example.test/jobs/1", "2026-01-01T00:00:00Z"),
    )
    conn.commit()

    assert migrate(conn) == []
    row = conn.execute("SELECT * FROM opportunities WHERE opportunity_id=?", (opportunity_id,)).fetchone()
    assert row["opportunity_id"] == opportunity_id
    assert row["engagement_type"] == "internship"
    assert row["routing_state"] == "included"
    assert set(json.loads(row["profile_routes_json"])) == {
        "student-early-career",
        "new-grad",
        "all-opportunities",
    }
    conn.close()


def test_a_migration_that_fails_partway_leaves_no_partial_schema_and_runs_again(tmp_path, monkeypatch):
    conn = connect(tmp_path / "db.sqlite3")
    migrate(conn)
    shipped = dbm._available_migrations()
    version = shipped[-1][0] + 1
    name = f"{version:04d}_test.sql"

    def columns() -> set[str]:
        return {row["name"] for row in conn.execute("PRAGMA table_info(meta)")}

    broken = "ALTER TABLE meta ADD COLUMN added_by_test TEXT;\nINSERT INTO no_such_table VALUES (1);"
    monkeypatch.setattr(dbm, "_available_migrations", lambda: [*shipped, (version, name, broken)])
    with pytest.raises(sqlite3.OperationalError):
        migrate(conn, upgrade=True)
    assert "added_by_test" not in columns()
    assert current_version(conn) == version - 1

    fixed = "ALTER TABLE meta ADD COLUMN added_by_test TEXT;"
    monkeypatch.setattr(dbm, "_available_migrations", lambda: [*shipped, (version, name, fixed)])
    assert migrate(conn, upgrade=True) == [version]
    assert "added_by_test" in columns()
    assert current_version(conn) == version
    # The connection is back in its usual transaction mode for the rest of the app.
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('after-test', 'x')")
    conn.rollback()
    assert conn.execute("SELECT 1 FROM meta WHERE key='after-test'").fetchone() is None
