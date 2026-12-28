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

    monkeypatch.setattr(opportunity_evaluation, "Provider", Provider)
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

    monkeypatch.setattr(opportunity_evaluation, "Provider", Provider)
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
    assert "can't be a match" in payload["instructions"] and "recent postings" in payload["instructions"]
    # A reasoning model gets low effort and room for its thinking, so 40 roles don't run out.
    assert payload["reasoning"] == {"effort": "low"}
    assert payload["max_output_tokens"] == opportunity_evaluation.REVIEW_TOKENS["reasoning"]
    assert "verdict" in payload["text"]["format"]["schema"]["required"]
    # What comes back is redacted too, and the call's facts are reported.
    assert "sam@example.invalid" not in result["matches"][0]["why"]
    assert meta == {
        "source": "api_key",
        "model": "gpt-5-mini",
        "chosen": "the first available of the app's evaluation models",
        "input_tokens": 120,
        "output_tokens": 40,
    }


def test_a_model_without_reasoning_gets_no_effort_setting():
    body = opportunity_evaluation._sized(
        {"model": "gpt-4o-mini"}, "gpt-4o-mini", {"reasoning": 9, "plain": 3}
    )
    assert body == {"model": "gpt-4o-mini", "max_output_tokens": 3}
    assert opportunity_evaluation.reasoning_model("gpt-5-mini")
    assert opportunity_evaluation.reasoning_model("gpt-6.2-sol")
    assert not opportunity_evaluation.reasoning_model("gpt-4o")
    assert not opportunity_evaluation.reasoning_model("gpt-5-chat-latest")


def test_reading_a_request_is_one_strict_call_and_its_answer_is_cleaned(tmp_path, monkeypatch):
    root = tmp_path / "Synthetic Workspace"
    initialize_workspace(root)
    calls = []
    answer = {
        "understood": {
            "location": "Los Angeles",
            "term": "summer 2027",
            "kind_of_opportunity": "internship",
            "level": None,
            "interests": ["hardware", "  "],
            "other_wants": ["small teams", "no pure software"],
        },
        "queries": [
            {"query": "hardware internship Los Angeles small company", "explores": False},
            {"query": "email sam@example.invalid", "explores": False},
            {"query": "", "explores": True},
        ],
        "question": None,
    }

    class Provider:
        def __init__(self, _root):
            pass

        def status(self):
            return {"chatgpt": False, "chatgpt_signed_in": False, "api_key": True}

        def models(self, source):
            return ["gpt-4o-mini"]

        def respond(self, source, body):
            calls.append(body)
            text = json.dumps(answer)
            return {"output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}]}

    monkeypatch.setattr(opportunity_evaluation, "Provider", Provider)
    evaluator = opportunity_evaluation.OpportunityEvaluator(root)
    request = {
        "request": "hands-on hardware near LA, small teams, write to sam@example.invalid",
        "today": "2026-12-22",
    }
    result, meta = evaluator.understand(request)
    (payload,) = calls
    assert payload["text"]["format"]["name"] == "find_request" and payload["text"]["format"]["strict"] is True
    assert "reasoning" not in payload and payload["max_output_tokens"] == 2000
    content = payload["input"][0]["content"]
    assert "sam@example.invalid" not in content and "small teams" in content
    assert result["understood"]["interests"] == ["hardware"]
    assert result["understood"]["other_wants"] == ["small teams", "no pure software"]
    # Empty queries go; a query with private details comes back redacted, and the caller checks it again.
    assert [row["query"] for row in result["queries"]][0] == "hardware internship Los Angeles small company"
    assert all("sam@example.invalid" not in row["query"] for row in result["queries"])
    assert len(result["queries"]) == 2 and result["question"] is None
    assert meta["model"] == "gpt-4o-mini" and meta["input_tokens"] is None


def _scripted(monkeypatch, answers, model="gpt-5-mini"):
    """A provider that answers each call from `answers` in order and records every body."""
    calls = []

    class Provider:
        def __init__(self, _root):
            pass

        def status(self):
            return {"chatgpt": False, "chatgpt_signed_in": False, "api_key": True}

        def models(self, source):
            return [model]

        def respond(self, source, body):
            calls.append(body)
            text = json.dumps(answers[len(calls) - 1])
            return {"output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}]}

    monkeypatch.setattr(opportunity_evaluation, "Provider", Provider)
    return calls


def test_skim_skills_and_follow_up_are_strict_calls_with_redacted_input(tmp_path, monkeypatch):
    root = tmp_path / "Synthetic Workspace"
    initialize_workspace(root)
    calls = _scripted(
        monkeypatch,
        [
            {"read": ["opp_1", "opp_2"]},
            {
                "roles": [
                    {"role_id": "opp_1", "skills": [{"name": "C++", "as_written": "cpp", "required": True}]}
                ]
            },
            {
                "reply": "The second one is at a 12-person lab; write to sam@example.invalid.",
                "action": "sideways",
                "queries": ["small analog labs Torrance internship", "  "],
            },
        ],
    )
    evaluator = opportunity_evaluation.OpportunityEvaluator(root)
    skimmed, _meta = evaluator.skim({"request": "hardware near LA", "entries": [["opp_1", "Intern"]]})
    read, _meta = evaluator.skills({"roles": [{"role_id": "opp_1", "requirements": "cpp"}]})
    answered, _meta = evaluator.follow_up(
        {"request": "hardware near LA", "follow_ups": ["more like the second one, email sam@example.invalid"]}
    )
    names = [body["text"]["format"]["name"] for body in calls]
    assert names == ["find_skim", "find_skills", "find_follow_up"]
    assert all(body["text"]["format"]["strict"] is True for body in calls)
    assert all(body["reasoning"] == {"effort": "low"} for body in calls)
    assert [body["max_output_tokens"] for body in calls] == [
        opportunity_evaluation.SKIM_TOKENS["reasoning"],
        opportunity_evaluation.SKILLS_TOKENS["reasoning"],
        opportunity_evaluation.FOLLOW_UP_TOKENS["reasoning"],
    ]
    assert "sam@example.invalid" not in calls[2]["input"][0]["content"]
    assert skimmed["read"] == ["opp_1", "opp_2"] and read["roles"][0]["skills"][0]["name"] == "C++"
    # The reply is cleaned, an unknown action becomes a plain answer, and empty queries go.
    assert "sam@example.invalid" not in answered["reply"] and answered["action"] == "answer"
    assert answered["queries"] == ["small analog labs Torrance internship"]


def test_the_review_can_name_companies_worth_emailing(tmp_path, monkeypatch):
    root = tmp_path / "Synthetic Workspace"
    initialize_workspace(root)
    calls = _scripted(
        monkeypatch,
        [
            {
                "verdict": "One small lab.",
                "matches": [],
                "also_consider": [],
                "companies_to_email": [{"result_id": "org_1", "why": "  Small   analog lab nearby.  "}],
                "assessments": [],
            }
        ],
    )
    answer, _meta = opportunity_evaluation.OpportunityEvaluator(root).review(
        {"candidates": [], "companies": []}
    )
    schema = calls[0]["text"]["format"]["schema"]
    assert "companies_to_email" in schema["required"]
    assert answer["companies_to_email"] == [{"result_id": "org_1", "why": "Small analog lab nearby."}]
