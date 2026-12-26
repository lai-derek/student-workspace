"""A draft that keeps reading still ends with an answer."""

import json
from types import SimpleNamespace

from student_workspace.agent import runner


def test_the_last_reading_turn_has_to_answer(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "discover", lambda _root: ({}, {}))
    monkeypatch.setattr(runner, "READING_TURNS", 3)
    choices = []

    def respond(_source, payload):
        choices.append(payload.get("tool_choice"))
        if payload.get("tool_choice") != "none":
            call = {
                "type": "function_call",
                "call_id": f"c{len(choices)}",
                "name": "missing",
                "arguments": "{}",
            }
            return {"output": [call]}
        text = {"type": "output_text", "text": json.dumps({"answer": "done"})}
        return {"output": [{"type": "message", "content": [text]}]}

    same = SimpleNamespace(text=lambda value: value, data=lambda value: value)
    run = SimpleNamespace(root=tmp_path, privacy=same, scratch={}, data={"model": "m", "source": "chatgpt"})
    result = runner.structured(
        SimpleNamespace(respond=respond),
        run,
        instructions="Answer.",
        name="answer",
        output_schema={"type": "object"},
        content=[{"type": "input_text", "text": "Go"}],
        read_focus={},
    )
    assert result == {"answer": "done"}
    assert choices == [None, None, None, "none"]
