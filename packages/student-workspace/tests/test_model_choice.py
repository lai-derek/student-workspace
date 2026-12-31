"""One saved model choice per connection, resolved the same way by every AI feature (F1)."""

from __future__ import annotations

import pytest

import test_ai_foundation as foundation
from ai_services import OTHER, SUGGESTED
from student_workspace.agent import model_choice
from student_workspace.agent.model_choice import ModelChoiceError, resolve
from student_workspace.agent.provider import Provider
from student_workspace.state import WorkspaceStateError
from test_ai_foundation import API_KEY, APP, HEADERS, MODEL, client, keyed_status, message, post

root = foundation.root
wire = foundation.wire

ASTRA_FIRST = ["gpt-6.2-astra", "gpt-6.2-sol", "gpt-5-mini"]
BOTH = {"chatgpt": True, "api_key": True}
KEY_ONLY = {"chatgpt": False, "api_key": True}
CHATGPT_ONLY = {"chatgpt": True, "api_key": False}


@pytest.fixture
def keyed(monkeypatch):
    """An API-key connection without Windows credential storage; requests still go over the wire."""
    status = keyed_status()
    monkeypatch.setattr(Provider, "status", lambda self: dict(status))
    monkeypatch.setattr(Provider, "credential", lambda self, source, rejected=None: API_KEY)


class Lister:
    """The provider's model listing; counts calls so a test can see nothing else was sent."""

    def __init__(self, models):
        self.models = models
        self.calls: list[str] = []

    def __call__(self, source):
        self.calls.append(source)
        return list(self.models)


def test_sol_is_suggested_even_when_astra_is_listed_first(root):
    choice = resolve(root, CHATGPT_ONLY, Lister(ASTRA_FIRST))
    assert (choice.source, choice.model, choice.origin) == ("chatgpt", "gpt-6.2-sol", "suggested")


def test_without_sol_nothing_is_chosen_silently(root):
    with pytest.raises(ModelChoiceError) as caught:
        resolve(root, CHATGPT_ONLY, Lister(["gpt-6.2-astra", "gpt-5-mini"]))
    assert caught.value.problem == "choose_model"
    assert caught.value.alternatives == ["gpt-6.2-astra", "gpt-5-mini"]


def test_saved_default_then_explicit_override(root):
    model_choice.save_preference(root, source="chatgpt", model="gpt-6.2-astra")
    saved = resolve(root, BOTH, Lister(ASTRA_FIRST))
    assert (saved.model, saved.origin) == ("gpt-6.2-astra", "saved")
    override = resolve(root, BOTH, Lister(ASTRA_FIRST), source="chatgpt", model="gpt-5-mini")
    assert (override.model, override.origin) == ("gpt-5-mini", "run")


def test_saved_model_that_disappeared_offers_alternatives(root):
    model_choice.save_preference(root, source="chatgpt", model="gpt-6.1-sol")
    lister = Lister(ASTRA_FIRST)
    with pytest.raises(ModelChoiceError) as caught:
        resolve(root, CHATGPT_ONLY, lister)
    assert caught.value.problem == "model_unavailable"
    assert "gpt-6.1-sol" in str(caught.value) and caught.value.alternatives == ASTRA_FIRST
    assert lister.calls == ["chatgpt"]  # only the listing; no request was sent


def test_saved_connection_gone_is_not_switched_silently(root):
    # Moving from a plan to a billed API key (or back) needs the student's choice.
    model_choice.save_preference(root, source="chatgpt", model="gpt-6.2-sol")
    lister = Lister(ASTRA_FIRST)
    with pytest.raises(ModelChoiceError) as caught:
        resolve(root, KEY_ONLY, lister)
    assert caught.value.problem == "choose_connection" and lister.calls == []


def test_a_snapshot_keeps_a_running_job_on_its_model(root):
    model_choice.save_preference(root, source="chatgpt", model="gpt-6.2-sol")
    started = model_choice.preference(root)
    model_choice.save_preference(root, source="chatgpt", model="gpt-6.2-astra")
    assert resolve(root, CHATGPT_ONLY, Lister(ASTRA_FIRST), saved=started).model == "gpt-6.2-sol"
    assert resolve(root, CHATGPT_ONLY, Lister(ASTRA_FIRST)).model == "gpt-6.2-astra"


def test_a_late_save_from_an_older_chooser_is_refused(root):
    first = model_choice.save_preference(root, source="chatgpt", model="gpt-6.2-sol")
    model_choice.save_preference(root, source="chatgpt", model="gpt-6.2-astra")
    with pytest.raises(WorkspaceStateError, match="changed in another window"):
        model_choice.save_preference(
            root, source="chatgpt", model="gpt-5-mini", expect_revision=first["revision"] - 1
        )
    assert model_choice.preference(root)["models"]["chatgpt"] == "gpt-6.2-astra"


def test_older_workspaces_read_as_nothing_saved(root):
    assert model_choice.preference(root) == {
        "connection": None,
        "models": {},
        "revision": 0,
        "updated_at": None,
    }


def test_runs_use_the_saved_default_after_restart_and_a_change_applies_to_the_next_run(root, wire, keyed):
    api = client(root)
    view = api.get(APP + "/model-choice").json()
    # Nothing saved: the connection's usual model is used although the listing puts another first.
    source, first, second = MODEL["source"], MODEL["model"], OTHER[MODEL["source"]]
    assert view["effective"] == {"source": source, "model": SUGGESTED[source], "origin": "suggested"}
    saved = post(api, APP + "/model-choice", {"source": source, "model": first})
    assert saved["effective"]["origin"] == "saved"

    restarted = client(root)  # a new service reads the saved choice from the workspace
    wire.output.append(message("First answer."))
    run = post(restarted, APP + "/runs", {"prompt": "Hello"})
    assert run["model"] == first and run["model_origin"] == "saved"
    assert wire.calls[-1][1]["model"] == first

    post(restarted, APP + "/model-choice", {"source": source, "model": second})
    wire.output.append(message("Second answer."))
    later = post(restarted, APP + "/runs", {"prompt": "Again"})
    assert later["model"] == second and wire.calls[-1][1]["model"] == second


def test_a_missing_choice_refuses_before_any_request(root, wire, keyed):
    api = client(root)
    # The saved connection isn't connected; another may be billed differently.
    saved = "api_key" if MODEL["source"] == "chatgpt" else "chatgpt"
    model_choice.save_preference(root, source=saved, model="synthetic-sol")
    gets, calls = len(wire.gets), len(wire.calls)
    refused = api.post(APP + "/runs", json={"prompt": "Hi"}, headers=HEADERS)
    assert refused.status_code == 400
    assert refused.json()["model_choice"]["problem"] == "choose_connection"
    assert len(wire.calls) == calls and len(wire.gets) == gets  # nothing reached the provider
