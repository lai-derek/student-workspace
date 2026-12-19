"""A follow-up carries only the selected conversation's earlier turns, bounded, as text (U3)."""

from __future__ import annotations

import test_ai_foundation as foundation
from student_workspace.agent import runner
from test_ai_foundation import APP, client, message, post
from test_model_choice import keyed  # noqa: F401 - fixture

root = foundation.root
wire = foundation.wire


def test_follow_up_context_reaches_the_model(root, wire, keyed):  # noqa: F811
    api = client(root)
    wire.output.append(message("Thursday works."))
    earlier = [
        {"role": "user", "text": "Which day is the interview?"},
        {"role": "assistant", "text": "The posting says Thursday."},
    ]
    post(api, APP + "/runs", {"prompt": "And what time?", "history": earlier})
    sent = wire.calls[-1][1]["input"]
    assert [item["role"] for item in sent] == ["user", "assistant", "user"]
    assert sent[0]["content"] == "Which day is the interview?"
    assert sent[1]["content"] == "The posting says Thursday."
    assert sent[2]["content"].endswith("And what time?")


def test_prior_turns_are_bounded_and_never_replay_tools():
    turns = [{"role": "user", "text": "x" * 5000}] + [
        {"role": "assistant", "text": f"reply {n}"} for n in range(10)
    ]
    turns.append({"role": "tool", "text": "call_1 approved"})
    kept = runner.prior_turns(turns)
    assert len(kept) <= runner.PRIOR_TURNS
    assert all(item["role"] in {"user", "assistant"} for item in kept)
    assert all(len(item["content"]) <= runner.PRIOR_CHARS for item in kept)
