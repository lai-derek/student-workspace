"""The core's data version: one step per resume (Studio) database migration.

JSON records have no migrations yet. When one needs one, it joins this list, so the data version
rises with it. Migrations are never deleted.
"""

from __future__ import annotations

from pathlib import Path

from .studio import db as studio_db


def migrations() -> list[str]:
    return [f"studio/{name}" for name in studio_db.migration_names()]


def migrate(root: Path) -> None:
    if (Path(root) / studio_db.DB_RELATIVE).is_file():
        studio_db.connect(root, upgrade=True).close()
