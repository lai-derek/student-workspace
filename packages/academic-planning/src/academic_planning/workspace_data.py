"""Academic Planning's data version: one step per schedule database version.

The schedule database (`knowledge/academics/schedules.sqlite`) refuses any version but its own, so
an upgrade happens only here, inside the core's migration step. Migrations are never deleted.
"""

from pathlib import Path

from .scheduling import VERSION


def migrations():
    return [f"schedules/{version}" for version in range(1, VERSION + 1)]


def migrate(root: Path) -> None:
    """Version 1 is the first; later versions add their upgrade here."""
