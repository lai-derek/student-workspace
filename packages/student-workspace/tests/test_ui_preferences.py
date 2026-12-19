"""Shell display preferences persist per workspace and never touch records (0.13.0)."""

from __future__ import annotations

import pytest

from student_workspace import ui_preferences
from student_workspace.state import WorkspaceStateError
from student_workspace.workspace import initialize_workspace


@pytest.fixture
def root(tmp_path):
    workspace = tmp_path / "workspace"
    initialize_workspace(workspace)
    return workspace


def test_defaults_for_an_older_workspace(root):
    prefs = ui_preferences.read(root)
    assert prefs["theme"] == "system" and prefs["tracker_view"] == "board" and prefs["tracker_pins"] == []


def test_changes_persist_and_leave_other_preferences_alone(root):
    ui_preferences.update(root, {"theme": "dark", "tracker_pins": ["app_1", "app_1", "app_2"]})
    ui_preferences.update(root, {"tracker_view": "table", "tracker_order": {"applied": ["app_2", "app_1"]}})
    prefs = ui_preferences.read(root)
    assert prefs["theme"] == "dark" and prefs["tracker_view"] == "table"
    assert prefs["tracker_pins"] == ["app_1", "app_2"]
    assert prefs["tracker_order"] == {"applied": ["app_2", "app_1"]}


def test_invalid_values_are_refused(root):
    with pytest.raises(WorkspaceStateError):
        ui_preferences.update(root, {"theme": "neon"})
    with pytest.raises(WorkspaceStateError):
        ui_preferences.update(root, {"status": "applied"})
    assert ui_preferences.read(root)["theme"] == "system"
