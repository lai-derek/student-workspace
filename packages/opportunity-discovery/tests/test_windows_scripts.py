"""Static and native-Windows contracts for Windows entry points."""

from pathlib import Path

import pytest

from opportunity_discovery.cli import build_parser
from opportunity_discovery.tool_setup import TASK_NAME, register_task

REPO_ROOT = Path(__file__).parent.parent


def _script(name: str) -> str:
    return (REPO_ROOT / "scripts" / name).read_text(encoding="utf-8")


def test_scheduled_run_uses_the_apps_python_and_global_options_first():
    script = _script("run.ps1")

    assert "python\\python.exe" in script
    assert (
        "& $PythonPath -s -B -m opportunity_discovery.cli --quiet --workspace $workspace run *>> $log"
        in script
    )
    assert '".student-workspace\\opportunity-discovery\\logs"' in script
    # Windows PowerShell 5.1 has no $PSScriptRoot while it binds parameters.
    assert "$PSScriptRoot" not in script[: script.index("\n)")]


def test_scheduled_run_argument_order_matches_cli_parser():
    args = build_parser().parse_args(["--quiet", "--workspace", "W", "run"])

    assert args.quiet is True
    assert args.collector_workspace == "W"
    assert args.command == "run"
    with pytest.raises(SystemExit) as exc_info:
        build_parser().parse_args(["run", "--quiet"])
    assert exc_info.value.code == 2


def test_scheduled_run_preserves_opdisc_exit_code():
    script = _script("run.ps1")

    capture = script.index("$code = $LASTEXITCODE")
    exit_statement = script.index("exit $code")
    assert capture < exit_statement


def test_task_registration_targets_one_workspace_and_never_runs_unasked(tmp_path):
    script = _script("register-task.ps1")

    assert "[string]$WorkspacePath" in script
    assert '-WorkspacePath `"$workspace`" -PythonPath `"$PythonPath`"' in script
    assert "-Force" in script
    command = register_task(tmp_path, script=tmp_path / "register-task.ps1")
    assert command[-2:] == ["-TaskName", TASK_NAME]
    assert command[command.index("-WorkspacePath") + 1] == str(tmp_path)
    assert TASK_NAME != "OpportunityDiscovery"
