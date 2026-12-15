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
