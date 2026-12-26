"""Opportunity Discovery's data version, including collection and private Outreach.

The core's migration step calls `migrate`; nothing else upgrades an existing database.
Migrations are never deleted.
"""

from __future__ import annotations

from pathlib import Path

from . import db as dbm
from .config import collector_dir
from .review import name_board_employers
from .tool_setup import repair_task


def migrations() -> list[str]:
    collection = [f"collection/{name}" for name in dbm.migration_names()]
    # Keep the ten 0.6.0 collection migrations first and append later changes in order.
    return [*collection[:10], "outreach/0001_manual_records", *collection[10:], "outreach/0002_company_watch"]


def migrate(root: Path) -> None:
    # The first Outreach format starts empty and creates its file only on the first edit.
    path = collector_dir(root) / "data" / "opdisc.sqlite3"
    if path.is_file():
        conn = dbm.connect(path)
        try:
            dbm.migrate(conn, upgrade=True)
        finally:
            conn.close()


def on_launch(root: Path) -> None:
    """Correct employers' names on the board, and re-register the daily collection task if the
    program has moved since it was registered."""
    name_board_employers(root)
    repair_task(root)
