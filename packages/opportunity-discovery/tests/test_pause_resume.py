"""Pausing and resuming the app's collection, with the real collector and synthetic sources."""

import json
import shutil
import subprocess
import time
from contextlib import closing
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from opportunity_discovery import collection, paused_run, runner
from opportunity_discovery.config import collector_dir, load_workspace_config
from opportunity_discovery.discovery import default_manifest_path
from opportunity_discovery.models import RunSummary
from tests.helpers import source, write_sources_toml
from tests.section import section
from tests.test_review import make_workspace

SOURCES = ["feed-1", "feed-2", "feed-3"]

# The real command line, except that fetching `feed-2` hangs while the block file exists.
COLLECTOR = """
import sys, time
from pathlib import Path
from opportunity_discovery import cli, pipeline

real = pipeline.run_source

def run_source(spec, fetcher, **kwargs):
    with open({log!r}, "a", encoding="utf-8") as fh:
        fh.write(spec.source_id + "\\n")
    if spec.source_id == "feed-2" and Path({block!r}).exists():
        time.sleep(60)
    return real(spec, fetcher, **kwargs)

pipeline.run_source = run_source
raise SystemExit(cli.main(sys.argv[1:]))
"""


class Refresh:
    """One synthetic workspace whose app collections run through COLLECTOR."""

    def __init__(self, tmp_path: Path, monkeypatch) -> None:
        self.root = make_workspace(tmp_path)
        self.log = tmp_path / "fetched.txt"
        self.block = tmp_path / "block"
        self.block.touch()
        self.processes: list[subprocess.Popen] = []
        self.evaluated: list[bool] = []
        self._packages(tmp_path, monkeypatch)
        script = COLLECTOR.format(log=str(self.log), block=str(self.block))

        def launch(command, **kwargs):
            module = command.index("-m")
            process = subprocess.Popen([*command[:module], "-c", script, *command[module + 2 :]], **kwargs)
            self.processes.append(process)
            return process

        monkeypatch.setattr(collection, "subprocess", SimpleNamespace(Popen=launch, PIPE=subprocess.PIPE))
        monkeypatch.setattr(
            collection, "after_collection", lambda *_args, **_kwargs: self.evaluated.append(True)
        )

    def _packages(self, tmp_path: Path, monkeypatch) -> None:
        packages = tmp_path / "packages"
        shadow = packages / "opportunity-discovery"
        (shadow / "config").mkdir(parents=True)
        manifest = "student-workspace-tool.json"
        shutil.copy2(Path(__file__).parents[1] / manifest, shadow / manifest)
        monkeypatch.setenv("STUDENT_WORKSPACE_PACKAGES", str(packages))
        config, errors = load_workspace_config(self.root)
        assert not errors
        specs = []
        for number, source_id in enumerate(SOURCES, 1):
            feed = tmp_path / f"{source_id}.json"
            posting = {
                "title": f"Engineering Intern {number}",
                "organization": f"Synthetic Lab {number}",
                "url": f"https://synthetic.example/intern-{number}",
                "description": "Summer engineering internship. Python and hardware bench testing.",
            }
            feed.write_text(json.dumps({"opportunities": [posting]}), encoding="utf-8")
            spec = source(
                source_id=source_id,
                display_name=source_id,
                adapter="jsonfeed",
                endpoint_config={"url": feed.as_uri(), "records_path": "opportunities"},
                official_source=False,
                categories=["internship"],
            )
            specs.append({key: value for key, value in asdict(spec).items() if value is not None})
        write_sources_toml(config, specs)

    @property
    def data(self) -> Path:
        return collector_dir(self.root) / "data"

    def fetched(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").split() if self.log.exists() else []

    def titles(self) -> list[str]:
        path = default_manifest_path(self.root).parent / "candidates.jsonl"
        return sorted(json.loads(line)["title"] for line in path.read_text(encoding="utf-8").splitlines())

    def job(self):
        return collection._jobs[self.root.resolve()]

    def wait_until_stuck_in_second_source(self) -> None:
        until = time.monotonic() + 30
        while "feed-2" not in self.fetched():
            assert time.monotonic() < until and not self.job().finished.is_set()
            time.sleep(0.02)

    def pause_mid_run(self, app) -> None:
        app.post("/collection")
        self.wait_until_stuck_in_second_source()
        assert collection.start(self.root, force=True) is self.job() and len(self.processes) == 1
        started = time.monotonic()
        assert app.post("/collection/pause")["status"] in {"pausing", "paused"}
        assert self.job().finished.wait(20)
        assert time.monotonic() - started < 10

    def resume(self, app) -> None:
        self.block.unlink(missing_ok=True)
        started = app.post("/collection")
        assert self.job().finished.wait(60)
        return started


@pytest.fixture
def refresh(tmp_path, monkeypatch):
    setup = Refresh(tmp_path, monkeypatch)
    yield setup
    for process in setup.processes:
        if process.poll() is None:
            process.kill()
    for job in collection._jobs.values():
        job.finished.wait(20)
    collection._jobs.clear()


def test_pause_keeps_finished_sources_and_resume_checks_only_the_rest(refresh):
    with section(refresh.root) as app:
        refresh.pause_mid_run(app)
        status = app.get("/collection")
        assert (status["status"], status["checked"], status["total"]) == ("paused", 1, 3)
        assert status["failure"] is None
        assert refresh.processes[0].poll() == 4
        assert not (refresh.data / "run.lock").exists()
        assert refresh.titles() == ["Engineering Intern 1"]
        assert not refresh.evaluated

        # The resumed job starts from the paused count, not from zero.
        assert refresh.resume(app)["checked"] >= 1
        finished = app.get("/collection")
        assert (finished["status"], finished["checked"], finished["total"]) == ("completed", 3, 3)

    assert refresh.fetched() == ["feed-1", "feed-2", "feed-2", "feed-3"]
    assert refresh.titles() == [f"Engineering Intern {number}" for number in (1, 2, 3)]
    assert not paused_run.path(refresh.data).exists()
    assert refresh.evaluated == [True]
    output = default_manifest_path(refresh.root).parent
    summary = json.loads((output / "run_summary.json").read_text(encoding="utf-8"))
    assert (summary["sources_succeeded"], summary["opportunities_new"]) == (3, 3)
    # The pause published results without moving the delta checkpoint past them.
    delta = json.loads((output / "delta_packet.json").read_text(encoding="utf-8"))
    assert delta["counts"]["delta_before_filtering"] == 3


def test_paused_refresh_survives_a_restart(refresh):
    with section(refresh.root) as app:
        refresh.pause_mid_run(app)
    collection._jobs.clear()
    with section(refresh.root) as app:
        status = app.get("/collection")
        assert (status["status"], status["checked"], status["total"]) == ("paused", 1, 3)


def test_collector_killed_with_the_app_is_published_and_resumable_at_next_launch(refresh):
    with section(refresh.root) as app:
        app.post("/collection")
        refresh.wait_until_stuck_in_second_source()
        refresh.processes[0].kill()
        assert refresh.job().finished.wait(20)
    collection._jobs.clear()
    assert not default_manifest_path(refresh.root).exists()
    with section(refresh.root) as app:
        with collection._publishing:  # Wait for the launch export.
            pass
        status = app.get("/collection")
        assert (status["status"], status["checked"], status["total"]) == ("paused", 1, 3)
        assert refresh.titles() == ["Engineering Intern 1"]
        refresh.resume(app)
        assert app.get("/collection")["status"] == "completed"
    assert refresh.fetched().count("feed-1") == 1


def test_stale_paused_refresh_starts_over(refresh):
    with section(refresh.root) as app:
        refresh.pause_mid_run(app)
        saved = paused_run.path(refresh.data)
        document = json.loads(saved.read_text(encoding="utf-8"))
        document["started_at"] = (datetime.now(UTC) - timedelta(hours=25)).isoformat()
        saved.write_text(json.dumps(document), encoding="utf-8")
        assert app.get("/collection")["status"] == "idle"

        refresh.resume(app)
        assert app.get("/collection")["status"] == "completed"
    assert refresh.fetched() == ["feed-1", "feed-2", "feed-1", "feed-2", "feed-3"]


def test_resume_drops_removed_sources_and_counts_closures_once(refresh, monkeypatch):
    cfg, _errors = load_workspace_config(refresh.root)
    closures = []
    monkeypatch.setattr(runner.Pipeline, "detect_closures", lambda *_args: closures.append(True))
    monkeypatch.setattr(runner.Pipeline, "process_source", lambda *_args: pytest.fail("nothing to check"))
    run = paused_run.PausedRun(
        run_id="run-paused",
        started_at=datetime.now(UTC).isoformat(),
        targets=["feed-1", "removed-source"],
        finished=["feed-1"],
        closed=True,
    )
    with closing(runner.ensure_ready(cfg)) as conn:
        runner.run_collect(conn, cfg, run.run_id, RunSummary(run.run_id, run.started_at), paused=run)
    assert run.targets == ["feed-1"] and not run.collecting
    assert not closures
    assert paused_run.load(cfg.paths.data_dir).summary["detail"]["due_sources"] == 1
