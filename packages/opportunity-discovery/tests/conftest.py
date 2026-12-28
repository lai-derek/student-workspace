"""Shared pytest fixtures. Reusable utilities live in tests.helpers."""

from __future__ import annotations

from pathlib import Path

import pytest

from opportunity_discovery.config import EngineConfig, load_config
from tests.helpers import make_db, render_engine_config_toml


@pytest.fixture(autouse=True)
def no_background_preparation(monkeypatch):
    """Creating an application starts no core preparation job; none outlives its test."""
    from student_workspace import preparation

    monkeypatch.setattr(preparation, "AUTO_PREPARE_DEFAULT", False)
    yield
    with preparation._MANAGERS_LOCK:
        managers = list(preparation._MANAGERS.values())
        preparation._MANAGERS.clear()
    for manager in managers:
        for application_id in list(manager._threads):
            manager.wait(application_id, timeout=60)


@pytest.fixture(autouse=True)
def no_real_connections(tmp_path_factory, monkeypatch):
    """A test never reads or changes this computer's saved AI connection or web search key, so none
    makes a real model call or search."""
    monkeypatch.delenv("EXA_API_KEY", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path_factory.mktemp("local-app-data")))
    from opportunity_discovery import posting_check
    from opportunity_discovery.single import JobAnswer

    monkeypatch.setattr(
        posting_check, "_asker", lambda _root: lambda _link, _url, _title: JobAnswer(None, "offline")
    )


@pytest.fixture()
def mock_fetcher():
    from tests.helpers import MockFetcher

    return MockFetcher()


@pytest.fixture()
def engine_config(tmp_path: Path) -> EngineConfig:
    cfg, errors = load_config(
        base_dir=tmp_path,
        path_overrides={
            "data_dir": str(tmp_path / "data"),
            "output_dir": str(tmp_path / "output"),
            "logs_dir": str(tmp_path / "logs"),
        },
    )
    assert not errors, errors
    cfg.fetch.respect_robots = False
    cfg.sources_file = tmp_path / "sources.toml"
    # materialize a real config file so CLI --config resolution matches
    cfg.config_path.parent.mkdir(parents=True, exist_ok=True)
    cfg.config_path.write_text(render_engine_config_toml(cfg), encoding="utf-8")
    return cfg


@pytest.fixture()
def db(tmp_path: Path):  # type: ignore[no-untyped-def]
    conn = make_db(tmp_path)
    yield conn
    conn.close()
