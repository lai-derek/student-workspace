"""Private per-workspace Home preferences."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from student_workspace.state import WorkspaceStateError, atomic_json, read_json, state_file, workspace_lock

from .config import COLLECTOR_STATE

Window = Literal["visit", "24h", "3d", "7d", "30d"]


class HomeSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    auto_evaluate: bool = True
    daily_cap: int = Field(default=15, ge=1, le=50)
    shortlist_count: int = Field(default=8, ge=1, le=20)
    freshness: Window = "3d"


def settings(root: Path) -> HomeSettings:
    try:
        return HomeSettings.model_validate(
            read_json(state_file(root, COLLECTOR_STATE, "home-settings.json"), {})
        )
    except ValidationError:
        raise WorkspaceStateError("Home settings have an invalid format.") from None


def save_settings(root: Path, value: HomeSettings) -> HomeSettings:
    with workspace_lock(root, "opportunity-home-settings"):
        path = state_file(root, COLLECTOR_STATE, "home-settings.json")
        atomic_json(path, value.model_dump())
    return value
