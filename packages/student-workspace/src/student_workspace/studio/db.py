"""The studio's SQLite database, inside the workspace, and its numbered migrations."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from time import monotonic, sleep

from ..state import STATE_DIR, require_workspace

DB_RELATIVE = f"{STATE_DIR}/student-workspace/studio.sqlite3"
MIGRATIONS = Path(__file__).parent / "migrations"
LOCK_TIMEOUT = 10


def connect(root: Path) -> sqlite3.Connection:
    """Open the workspace's studio database, creating or upgrading it as needed."""
    root, _metadata = require_workspace(root)
    path = root / DB_RELATIVE
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=LOCK_TIMEOUT, autocommit=True)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        _enable_wal(conn)
        migrate(conn)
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


def migrate(conn: sqlite3.Connection) -> list[int]:
    """Apply pending migrations using explicit transactions on an autocommit connection."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    done = {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}
    applied = []
    for path in sorted(MIGRATIONS.glob("[0-9][0-9][0-9][0-9]_*.sql")):
        version = int(path.name[:4])
        if version in done:
            continue
        script = path.read_text(encoding="utf-8")
        conn.execute("BEGIN IMMEDIATE")
        try:
            # Another request may have applied this migration while we waited for the write lock.
            recorded = conn.execute(
                "SELECT 1 FROM schema_migrations WHERE version = ?", (version,)
            ).fetchone()
            if recorded is None:
                conn.executescript(script)
                conn.execute(
                    "INSERT INTO schema_migrations VALUES (?, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))",
                    (version,),
                )
                applied.append(version)
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    return applied
