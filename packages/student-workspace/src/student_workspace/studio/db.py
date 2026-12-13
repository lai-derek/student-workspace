"""The studio's SQLite database, inside the workspace, and its numbered migrations."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from time import monotonic, sleep

from ..state import STATE_DIR, WorkspaceStateError, require_workspace

DB_RELATIVE = f"{STATE_DIR}/student-workspace/studio.sqlite3"
MIGRATIONS = Path(__file__).parent / "migrations"
LOCK_TIMEOUT = 10


def migration_names() -> list[str]:
    """The studio's migration list, in order; part of the core's data version."""
    return [path.name for path in sorted(MIGRATIONS.glob("[0-9][0-9][0-9][0-9]_*.sql"))]


def connect(root: Path, *, upgrade: bool = False) -> sqlite3.Connection:
    """Open the workspace's studio database, creating it when it's new.

    An existing database is upgraded only with `upgrade`, which only the migration step passes.
    """
    root, _metadata = require_workspace(root)
    path = root / DB_RELATIVE
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=LOCK_TIMEOUT, autocommit=True)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        _enable_wal(conn)
        migrate(conn, upgrade=upgrade)
        conn.autocommit = sqlite3.LEGACY_TRANSACTION_CONTROL
    except BaseException:
        conn.close()
        raise
    return conn


def _enable_wal(conn: sqlite3.Connection) -> None:
    # Switching to WAL on first open can return SQLITE_BUSY without waiting for busy_timeout.
    deadline = monotonic() + LOCK_TIMEOUT
    while True:
        try:
            conn.execute("PRAGMA journal_mode = WAL").fetchone()
            return
        except sqlite3.OperationalError as exc:
            # The low byte is the primary code, e.g. SQLITE_BUSY for SQLITE_BUSY_RECOVERY.
            if exc.sqlite_errorcode & 0xFF != sqlite3.SQLITE_BUSY or monotonic() >= deadline:
                raise
            sleep(0.02)


def _applied_versions(conn: sqlite3.Connection, known: set[int], *, upgrade: bool) -> set[int]:
    table = conn.execute(
        "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'schema_migrations'"
    ).fetchone()
    if table is None:
        return set()
    done = {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}
    if done - known:
        raise WorkspaceStateError(
            "The resume database is from a newer version of Student Workspace; install that version."
        )
    if done and known - done and not upgrade:
        raise WorkspaceStateError(
            "The resume database needs updating; run `student-workspace migrate WORKSPACE` first."
        )
    return done


def migrate(conn: sqlite3.Connection, *, upgrade: bool = False) -> list[int]:
    """Apply pending migrations in one transaction on an autocommit connection.

    A new database gets every migration. An existing one is upgraded only with `upgrade`, and one
    with migrations this code doesn't know is refused.
    """
    paths = [(int(name[:4]), MIGRATIONS / name) for name in migration_names()]
    known = {version for version, _ in paths}
    if _applied_versions(conn, known, upgrade=upgrade) == known:
        return []

    applied = []
    conn.execute("BEGIN IMMEDIATE")
    try:
        # Another opener may have initialized the database while we waited for the write lock.
        done = _applied_versions(conn, known, upgrade=upgrade)
        if not done:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations"
                " (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
            )
        for version, path in paths:
            if version in done:
                continue
            conn.executescript(path.read_text(encoding="utf-8"))
            conn.execute(
                "INSERT INTO schema_migrations VALUES (?, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))",
                (version,),
            )
            done.add(version)
            applied.append(version)
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    return applied
