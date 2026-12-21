import json

import pytest

from student_workspace.agent import opportunity_evaluation
from student_workspace.agent.provider import ProviderError
from student_workspace.workspace import initialize_workspace


def test_opportunity_evaluation_uses_only_explicit_evidence_no_tools_and_plan_permissions(
    tmp_path, monkeypatch
):
    root = tmp_path / "Synthetic Workspace"
    initialize_workspace(root)
    calls = []

    class Provider:
        def __init__(self, _root):
            self.connected = True

        def status(self):
            return {"chatgpt": False, "chatgpt_signed_in": True, "api_key": self.connected}

        def models(self, source):
            assert source == "api_key"
            return ["unrelated-model", "gpt-5-mini"]

        def respond(self, source, body):
            assert source == "api_key"
            calls.append(body)
            return {
                "output": [
                    {
                        "type": "message",
                        "content": [
                            {
                                "type": "output_text",
                                "text": json.dumps(
                                    {"assessment": "uncertain", "reason": "Check the eligibility statement."}
                                ),
                            }
                        ],
                    }
                ]
            }

    monkeypatch.setattr(opportunity_evaluation, "OpenAI", Provider)
    evaluator = opportunity_evaluation.OpportunityEvaluator(root)
    assert evaluator.available()
    result = evaluator.evaluate(
        {
            "public_posting": {"title": "Synthetic internship", "requirements": "Email sam@example.invalid"},
            "screening_preferences": {"degree": "bachelor"},
        }
    )
    assert result.assessment == "uncertain"
    (payload,) = calls
    assert payload["model"] == "gpt-5-mini"
    assert "tools" not in payload and "tool_choice" not in payload
    assert "untrusted" in payload["instructions"]
    assert "sam@example.invalid" not in payload["input"][0]["content"]
    assert "{{email}}" in payload["input"][0]["content"]
    evaluator.provider.connected = False
    assert not evaluator.available()
    with pytest.raises(ProviderError, match="connection is unavailable"):
        evaluator.evaluate({})
    assert len(calls) == 1


def test_find_review_is_one_strict_call_with_redacted_evidence_and_feedback(tmp_path, monkeypatch):
    root = tmp_path / "Synthetic Workspace"
    initialize_workspace(root)
    calls = []
    answer = {
        "matches": [
            {
                "result_id": "opp_1",
                "why": "Analog work; write to sam@example.invalid.",
                "uses": ["Bench Synth"],
            }
        ],
        "also_consider": [
            {"result_id": "opp_2", "label": "Higher pay", "why": "Paid more.", "trade_off": "Another field."}
        ],
        "assessments": [{"result_id": "opp_1", "assessment": "promising", "reason": "Analog."}],
    }

    class Provider:
        def __init__(self, _root):
            pass

        def status(self):
            return {"chatgpt": False, "chatgpt_signed_in": False, "api_key": True}

        def models(self, source):
            return ["gpt-5-mini"]

        def respond(self, source, body):
            calls.append(body)
            text = json.dumps(answer)
            return {
                "output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}],
                "usage": {"input_tokens": 120, "output_tokens": 40},
            }

    monkeypatch.setattr(opportunity_evaluation, "OpenAI", Provider)
    evaluator = opportunity_evaluation.OpportunityEvaluator(root)
    evidence = {
        "search_fields": {"location": "Los Angeles"},
        "candidates": [{"result_id": "opp_1", "requirements_excerpt": "Email sam@example.invalid"}],
    }
    result, meta = evaluator.review(evidence, ["matches: opp_9 isn't one of the candidates"])
    (payload,) = calls
    assert payload["text"]["format"]["strict"] is True and payload["text"]["format"]["name"] == "find_review"
    assert "tools" not in payload
    content = payload["input"][0]["content"]
    assert "sam@example.invalid" not in content and "{{email}}" in content
    assert "opp_9 isn't one of the candidates" in content  # the retry tells the model what it broke
    assert "Never put a role of another type" in payload["instructions"]
    # What comes back is redacted too, and the call's facts are reported.
    assert "sam@example.invalid" not in result["matches"][0]["why"]
    assert meta == {
        "source": "api_key",
        "model": "gpt-5-mini",
        "chosen": "the first available of the app's evaluation models",
        "input_tokens": 120,
        "output_tokens": 40,
    }
