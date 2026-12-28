"""Synthetic Home composition, actions and collection/evaluation integration."""

import hashlib
import json
import shutil
import subprocess
import sys
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event, Thread
from unittest.mock import MagicMock

import pytest
from student_workspace.agent.opportunity_evaluation import Evaluation, OpportunityEvaluator

from opportunity_discovery import auto_evaluation, collection, home, outreach, screening_worker, web
from opportunity_discovery.cli import main
from opportunity_discovery.config import load_workspace_config
from opportunity_discovery.discovery import default_manifest_path
from opportunity_discovery.home_settings import HomeSettings, save_settings
from opportunity_discovery.models import RunSummary
from opportunity_discovery.screening import set_screening_profile
from tests.helpers import source, write_sources_toml
from tests.section import section
from tests.test_review import make_workspace
from tests.test_screening import PROFILE, lead

NOW = datetime(2035, 8, 10, 18, tzinfo=UTC)
START_ENDPOINT = "/api/applications"


def candidate(index, *, ago=3, **fields):
    return lead(
        index,
        **{
            "canonical_url": f"https://synthetic.example/jobs/{index}",
            "routing_state": "included",
            "organization": f"Synthetic Employer {index}",
            "first_seen": (NOW - timedelta(hours=ago)).isoformat(),
            "last_changed": (NOW - timedelta(hours=ago)).isoformat(),
            **fields,
        },
    )


def publish(root: Path, items: list[dict]) -> None:
    manifest = default_manifest_path(root)
    manifest.parent.mkdir(parents=True, exist_ok=True)
    payload = "".join(json.dumps(item) + "\n" for item in items).encode()
    sha256 = hashlib.sha256(payload).hexdigest()
    (manifest.parent / "candidates.jsonl").write_bytes(payload)
    manifest.write_text(
        json.dumps(
            {
                "generation_id": sha256,
                "files": [{"filename": "candidates.jsonl", "sha256": sha256}],
            }
        ),
        encoding="utf-8",
    )


class FakeEvaluator:
    def __init__(self, *, connected=True, fail=False):
        self.connected = connected
        self.fail = fail
        self.calls = []

    def available(self):
        return self.connected

    def evaluate(self, evidence):
        self.calls.append(evidence)
        if self.fail:
            raise RuntimeError("Synthetic provider failure with secret-shaped diagnostic")
        return Evaluation(assessment="promising", reason="A plausible match for the year of study.")


def files(root):
    return {
        path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file()
    }


def test_home_read_only_freshness_company_watch_dates_and_actions(tmp_path, monkeypatch):
    root = make_workspace(tmp_path)
    monkeypatch.setattr(web, "dashboard", lambda root, window: home.dashboard(root, window, now=NOW))
    with section(root) as app:
        watched = app.post("/outreach", {"name": "North Example", "watched": True})
        assert app.get("/home")["items"] == []
        app.post(f"/outreach/{watched['id']}/follow-up", {"status": "waiting", "follow_up_on": "2035-08-13"})
        company = app.post(f"/outreach/{watched['id']}/contacts", {"name": "Synthetic Contact"})
        contact = company["contacts"][0]["id"]
        app.post(f"/outreach/{watched['id']}/contacts/{contact}/draft", {"body": "Synthetic private draft"})
        newer = candidate(
            1, ago=1, organization="North Example Ventures", provider="greenhouse", posted_date="2035-08-10"
        )
        strong = candidate(
            2, ago=28, organization="North Example", provider="ashby", posted_date="2035-08-09"
        )
        urgent = candidate(3, stated_deadline="2035-08-11", deadline_timezone="America/Los_Angeles")
        closed = candidate(4, application_state="closed")
        duplicate = candidate(5, canonical_url=newer["canonical_url"], ago=4)
        waiting = candidate(6)
        started = candidate(7)
        saved = candidate(8)
        inactive = candidate(9, active=False)
        publish(root, [newer, strong, urgent, closed, duplicate, waiting, started, saved, inactive])

        for item in (waiting, started):
            app.post("/add/collected", {"opportunity_id": item["opportunity_id"]})
        app.post(f"/items/{waiting['opportunity_id']}/actions/wait", {"wait_reason": "Synthetic wait"})
        app.post("", {"opportunity_id": started["opportunity_id"]}, prefix=START_ENDPOINT)

        before = files(root)
        response = app.get("/home", window="visit")
        assert app.get("/home", window="visit") == response
        assert files(root) == before
        assert [row["opportunity_id"] for row in response["items"]][:2] == [
            urgent["opportunity_id"],
            strong["opportunity_id"],
        ]
        by_id = {row["opportunity_id"]: row for row in response["items"]}
        assert set(by_id) == {item["opportunity_id"] for item in (newer, strong, urgent, saved)}
        assert by_id[strong["opportunity_id"]]["company_id"] == watched["id"]
        assert by_id[strong["opportunity_id"]]["contact_count"] == 1
        assert by_id[newer["opportunity_id"]]["company_id"] is None
        assert by_id[strong["opportunity_id"]]["posted_on"] == "2035-08-09"
        assert by_id[newer["opportunity_id"]]["posted_on"] == "2035-08-10"
        assert by_id[urgent["opportunity_id"]]["deadline"]["source"] == "stated"
        assert response["drafts"] == [{"id": watched["id"], "name": "North Example"}]
        assert response["follow_ups"][0]["date"] == "2035-08-13"
        assert "Synthetic private draft" not in json.dumps(response)
        assert strong["opportunity_id"] not in {
            item["opportunity_id"] for item in app.get("/home", window="24h")["items"]
        }

        app.post("/add/collected", {"opportunity_id": saved["opportunity_id"]})
        app.post("/add/collected", {"opportunity_id": newer["opportunity_id"]})
        app.post(f"/items/{newer['opportunity_id']}/actions/delete")
        assert {item["opportunity_id"] for item in app.get("/home")["items"]} == {
            strong["opportunity_id"],
            urgent["opportunity_id"],
        }
        home.mark_visit(root, response["as_of"], now=NOW)
        assert app.get("/home", window="visit")["items"] == []
        assert home.dashboard(root, "7d", now=NOW)["items"]


def test_a_newly_open_role_can_return_to_home_with_original_found_date(tmp_path):
    root = make_workspace(tmp_path)
    changed = candidate(1, ago=120, last_changed=NOW.isoformat(), change_events=["application-opened"])
    rechecked = candidate(2, ago=120, last_changed=NOW.isoformat(), change_events=[])
    reworded = candidate(3, ago=120, last_changed=NOW.isoformat(), change_events=["materially-changed"])
    publish(root, [changed, rechecked, reworded])

    [item] = home.dashboard(root, "24h", now=NOW)["items"]
    assert item["opportunity_id"] == changed["opportunity_id"]
    assert item["found_at"] == changed["first_seen"]
    assert item["changed_at"] == changed["last_changed"]


def test_default_on_off_persistence_daily_distinct_limit_and_cache_invalidation(tmp_path):
    root = make_workspace(tmp_path)
    first = candidate(1, ago=1)
    second = candidate(2, ago=2)
    publish(root, [first, second])
    fake = FakeEvaluator()
    with section(root) as app:
        assert app.get("/home/settings") == {
            "auto_evaluate": True,
            "daily_cap": 15,
            "shortlist_count": 5,
            "freshness": "3d",
        }
        values = app.get("/home/settings") | {"auto_evaluate": False, "shortlist_count": 1, "freshness": "7d"}
        assert app.post("/home/settings", values) == values
        app.post("/home/settings", {**values, "daily_cap": 0}, status=422)
    with section(root) as app:
        assert app.get("/home/settings") == values
    auto_evaluation.after_collection(root, evaluator=fake, now=NOW)
    assert not fake.calls

    save_settings(root, HomeSettings(daily_cap=1))
    offline = FakeEvaluator(connected=False)
    auto_evaluation.after_collection(root, evaluator=offline, now=NOW)
    assert not offline.calls and auto_evaluation.evaluations(root)["status"] == "disconnected"
    auto_evaluation.after_collection(root, evaluator=fake, now=NOW)
    assert len(fake.calls) == 1 and auto_evaluation.evaluations(root)["status"] == "limit"
    assert home.dashboard(root, "3d", now=NOW)["items"][0]["assessment"]["assessment"] == "promising"
    publish(root, [first | {"last_seen": NOW.isoformat(), "last_changed": NOW.isoformat()}, second])
    retry = FakeEvaluator()
    auto_evaluation.after_collection(root, evaluator=retry, now=NOW)
    assert not retry.calls

    next_day = NOW + timedelta(days=1)
    auto_evaluation.after_collection(root, evaluator=retry, now=next_day)
    assert len(retry.calls) == 1
    assert retry.calls[0]["public_posting"]["organization"] == second["organization"]
    changed = first | {
        "requirements_text": "Added a new class requirement.",
        "last_changed": next_day.isoformat(),
        "change_events": ["requirements-changed"],
    }
    publish(root, [changed, second])
    auto_evaluation.after_collection(root, evaluator=retry, now=next_day + timedelta(minutes=1))
    assert len(retry.calls) == 1
    auto_evaluation.after_collection(root, evaluator=retry, now=next_day + timedelta(days=1))
    assert len(retry.calls) == 2
    assert retry.calls[-1]["public_posting"]["requirements_text"] == changed["requirements_text"]


def test_auto_evaluation_uses_only_the_final_urgent_shortlist(tmp_path):
    root = make_workspace(tmp_path)
    save_settings(root, HomeSettings(shortlist_count=1, daily_cap=1))
    newest = candidate(1, ago=1)
    urgent = candidate(2, ago=20, stated_deadline="2035-08-11")
    publish(root, [newest, urgent])
    assert [row["opportunity_id"] for row in home.dashboard(root, None, now=NOW)["items"]] == [
        urgent["opportunity_id"]
    ]

    fake = FakeEvaluator()
    auto_evaluation.after_collection(root, evaluator=fake, now=NOW)
    assert [row["public_posting"]["organization"] for row in fake.calls] == [urgent["organization"]]

    # An occupied shortlist slot cannot make a hidden role eligible the following day.
    auto_evaluation.after_collection(root, evaluator=fake, now=NOW + timedelta(days=1))
    assert len(fake.calls) == 1


def test_an_interest_in_the_title_ranks_above_one_only_in_the_text(tmp_path):
    root = make_workspace(tmp_path)
    set_screening_profile(root, PROFILE | {"interest_keywords": ["electronics", "robotics", "software"]})
    text = "Interest in electronics and robotics is a plus."
    publish(
        root,
        [
            candidate(1, title="Communications Intern", requirements_text=text),
            candidate(2, title="Robotics Intern", requirements_text="Coursework in controls."),
        ],
    )
    items = home.dashboard(root, "24h", now=NOW)["items"]
    assert [item["title"] for item in items] == ["Robotics Intern", "Communications Intern"]


def test_old_postings_and_ones_for_later_years_rank_lower(tmp_path):
    root = make_workspace(tmp_path)
    set_screening_profile(
        root,
        PROFILE | {"interest_keywords": ["electronics"], "opportunity_focus": "early-opportunities"},
    )
    publish(
        root,
        [
            candidate(1, title="Electronics Intern A", requirements_text="College senior majoring in EE."),
            candidate(2, title="Electronics Intern B", provider="greenhouse", posted_date="2020-01-01"),
            candidate(3, title="Electronics Intern C", ago=20),
        ],
    )
    items = home.dashboard(root, "24h", now=NOW)["items"]
    assert items[0]["title"] == "Electronics Intern C"
    assert len(items) == 3


def test_auto_evaluation_uses_marked_visit_and_ignores_transient_filter(tmp_path):
    root = make_workspace(tmp_path)
    preferences = HomeSettings(freshness="visit")
    save_settings(root, preferences)
    cutoff = NOW - timedelta(minutes=20)
    home.mark_visit(root, cutoff.isoformat(), now=NOW)
    old = candidate(1, ago=1)
    at_cutoff = candidate(2, first_seen=cutoff.isoformat())
    rechecked = candidate(3, ago=48, last_changed=NOW.isoformat(), change_events=[])
    publish(root, [old, at_cutoff, rechecked])

    assert home.dashboard(root, None, now=NOW)["items"] == []
    assert len(home.dashboard(root, "7d", now=NOW)["items"]) == 3
    fake = FakeEvaluator()
    auto_evaluation.after_collection(root, evaluator=fake, now=NOW)
    assert not fake.calls

    changed = old | {
        "requirements_text": "Added an electronics lab requirement.",
        "last_changed": NOW.isoformat(),
        "change_events": ["reopened"],
    }
    publish(root, [changed, at_cutoff, rechecked])
    [visible] = home.dashboard(root, None, now=NOW)["items"]
    assert visible["opportunity_id"] == old["opportunity_id"]
    auto_evaluation.after_collection(root, evaluator=fake, now=NOW)
    assert [row["public_posting"]["organization"] for row in fake.calls] == [old["organization"]]
    assert home.dashboard(root, None, now=NOW)["window"] == "visit"


def test_auto_evaluation_excludes_saved_and_deduplicates_before_sending(tmp_path):
    root = make_workspace(tmp_path)
    saved = candidate(1, ago=1)
    duplicate = candidate(2, canonical_url=saved["canonical_url"])
    first = candidate(3, ago=2)
    second = candidate(4, canonical_url=first["canonical_url"], ago=4)
    publish(root, [saved, duplicate, first, second])
    with section(root) as app:
        app.post("/add/collected", {"opportunity_id": saved["opportunity_id"]})

    picks = home.dashboard(root, None, now=NOW)["items"]
    assert [row["opportunity_id"] for row in picks] == [first["opportunity_id"]]
    fake = FakeEvaluator()
    auto_evaluation.after_collection(root, evaluator=fake, now=NOW)
    assert [row["public_posting"]["organization"] for row in fake.calls] == [first["organization"]]


def test_provider_boundary_filters_labelled_values_in_real_collection_request_and_cache(tmp_path):
    root = make_workspace(tmp_path)
    set_screening_profile(
        root,
        PROFILE
        | {
            "interest_keywords": [
                "electronics",
                "The API key is test-fixture-only",
                "access token validation",
                "Private key:",
                "split-list-fixture",
                "Password:\nmultiline-list-fixture",
                "API key rotation",
            ]
        },
    )
    item = candidate(
        1,
        requirements_text="Digital circuits\nSecurity answer: excerpt-fixture\nPassword hashing",
        description_excerpt="National ID:\n\nmultiline-excerpt-fixture\ncontinuation-fixture",
    )
    publish(root, [item])
    evaluator = OpportunityEvaluator(root)
    provider = evaluator.provider = MagicMock()
    provider.status.return_value = {"chatgpt": False, "api_key": True}
    provider.models.return_value = ["gpt-5-mini"]

    def respond(source, body):
        return {
            "output": [
                {
                    "type": "message",
                    "content": [
                        {
                            "type": "output_text",
                            "text": json.dumps(
                                {
                                    "assessment": "promising",
                                    "reason": "Electronics fit.\nThe API key is reason-fixture",
                                }
                            ),
                        }
                    ],
                }
            ]
        }

    provider.respond.side_effect = respond
    auto_evaluation.after_collection(root, evaluator=evaluator, now=NOW)
    provider.respond.assert_called_once()
    body = provider.respond.call_args.args[1]
    assert "-fixture" not in body["input"][0]["content"]
    transmitted = json.loads(body["input"][0]["content"])
    assert transmitted["screening_preferences"]["places_chosen"]
    assert "places_chosen" in transmitted["screening_preferences"]["location_policy"]  # words, not a code
    assert transmitted["screening_preferences"]["interest_keywords"] == [
        "electronics",
        "access token validation",
        "API key rotation",
    ]
    assert transmitted["public_posting"]["requirements_text"] == "Digital circuits\nPassword hashing"
    assert "-fixture" not in json.dumps(auto_evaluation.evaluations(root))
    [pick] = home.dashboard(root, None, now=NOW)["items"]
    assert pick["assessment"] == {"assessment": "promising", "reason": "Electronics fit."}

    next_day = NOW + timedelta(days=1)
    changed = item | {
        "requirements_text": "Updated electronics requirements",
        "last_changed": next_day.isoformat(),
        "change_events": ["requirements-changed"],
    }
    publish(root, [changed])
    provider.respond.side_effect = RuntimeError("Password: diagnostic fixture")
    auto_evaluation.after_collection(root, evaluator=evaluator, now=next_day)
    assert provider.respond.call_count == 2
    assert "diagnostic fixture" not in json.dumps(auto_evaluation.evaluations(root))
    [pick] = home.dashboard(root, None, now=next_day)["items"]
    assert pick["assessment_state"] == "failed"
    assert pick["assessment"] is None


def test_provider_failure_and_overlapping_jobs_reserve_once(tmp_path):
    root = make_workspace(tmp_path)
    publish(root, [candidate(1)])
    entered = Event()
    release = Event()

    class BusyEvaluator(FakeEvaluator):
        def evaluate(self, evidence):
            entered.set()
            assert release.wait(5)
            return super().evaluate(evidence)

    fake = BusyEvaluator(fail=True)
    kwargs = {"evaluator": fake, "now": NOW}
    thread = Thread(target=auto_evaluation.after_collection, args=(root,), kwargs=kwargs)
    thread.start()
    try:
        assert entered.wait(5)
        assert home.dashboard(root, "3d", now=NOW)["items"][0]["assessment_state"] == "running"
        child = subprocess.run(
            [
                sys.executable,
                "-I",
                "-c",
                """
from pathlib import Path
from datetime import datetime
import sys
from opportunity_discovery.auto_evaluation import after_collection

class Unavailable:
    def available(self):
        return False

after_collection(Path(sys.argv[1]), evaluator=Unavailable(), now=datetime.fromisoformat(sys.argv[2]))
""",
                str(root),
                NOW.isoformat(),
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        assert not child.stderr
        assert auto_evaluation.evaluations(root)["status"] == "running"
    finally:
        release.set()
        thread.join(5)
    assert len(fake.calls) == 1
    assert auto_evaluation.evaluations(root)["status"] == "partial"
    assert home.dashboard(root, "3d", now=NOW)["items"][0]["assessment_state"] == "failed"
    auto_evaluation.after_collection(root, **kwargs)
    assert len(fake.calls) == 1
    assert "secret-shaped diagnostic" not in json.dumps(auto_evaluation.evaluations(root))


def test_local_screening_and_provider_input_allowlist(tmp_path):
    root = make_workspace(tmp_path)
    profile = PROFILE | {"citizenships": ["US"], "interest_keywords": ["physics"]}
    set_screening_profile(root, profile)
    allowed = candidate(1, ago=28)
    forbidden = candidate(
        2, graduation_window_language="Expected graduation between December 2031 and August 2032."
    )
    publish(
        root,
        [
            allowed
            | {"private_notes": "Do not send this", "work_auth_language": "US persons only for export"}
            | {
                "work_auth_language": None,
            },
            forbidden,
        ],
    )
    company = outreach.create_company(
        root, outreach.CompanyDetails(name=allowed["organization"], watched=True)
    )
    outreach.update_contact(
        root, company.id, outreach.ContactFields(name="Synthetic Contact", email="test@example.invalid")
    )
    fake = FakeEvaluator()
    auto_evaluation.after_collection(root, evaluator=fake, now=NOW)
    assert [row["public_posting"]["organization"] for row in fake.calls] == [allowed["organization"]]
    raw = json.dumps(fake.calls)
    assert "private_notes" not in raw and "test@example.invalid" not in raw and "citizenships" not in raw


def local_collection_feed(tmp_path, root, monkeypatch):
    packages = tmp_path / "packages"
    shadow = packages / "opportunity-discovery"
    (shadow / "config").mkdir(parents=True)
    manifest = "student-workspace-tool.json"
    shutil.copy2(Path(__file__).parents[1] / manifest, shadow / manifest)
    monkeypatch.setenv("STUDENT_WORKSPACE_PACKAGES", str(packages))
    config, errors = load_workspace_config(root)
    assert not errors
    feed = tmp_path / "example-feed.json"
    spec = source(
        source_id="example-feed",
        display_name="Synthetic feed",
        adapter="jsonfeed",
        endpoint_config={"url": feed.as_uri(), "records_path": "opportunities"},
        official_source=False,
        categories=["internship"],
    )
    write_sources_toml(config, [{key: value for key, value in asdict(spec).items() if value is not None}])
    feed.write_text(
        json.dumps(
            {
                "opportunities": [
                    {
                        "title": "Engineering Intern",
                        "organization": "Synthetic Lab",
                        "url": "https://synthetic.example/engineering-intern",
                        "description": "Summer engineering internship. Python and hardware bench testing.",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    return feed


def test_manual_and_scheduled_collection_use_persisted_results(tmp_path, monkeypatch):
    root = make_workspace(tmp_path)
    feed = local_collection_feed(tmp_path, root, monkeypatch)

    collected = Event()
    observed = []
    fake = FakeEvaluator()
    run_evaluation = auto_evaluation.after_collection

    def evaluate(_root, **kwargs):
        observed.append(home.collection_health(root))
        assert default_manifest_path(root).is_file()
        run_evaluation(root, evaluator=fake, **kwargs)
        collected.set()

    monkeypatch.setattr(auto_evaluation, "after_collection", evaluate)
    monkeypatch.setattr(collection, "after_collection", evaluate)
    with section(root) as app:
        app.post("/collection")
        assert collected.wait(10)
        progress = app.get("/collection")
        assert progress["status"] == "completed"
        assert progress["checked"] == progress["total"] == 1
    assert observed[0]["last_success"]
    assert fake.calls
    calls_after_refresh = len(fake.calls)

    # The Task Scheduler wrapper uses this invocation. No app or window is needed.
    assert main(["--workspace", str(root), "run", "--force"]) == 0
    assert len(observed) == 2 and observed[1]["last_success"] >= observed[0]["last_success"]
    assert len(fake.calls) == calls_after_refresh
    feed.unlink()
    assert main(["--workspace", str(root), "run", "--force"]) == 1
    assert len(observed) == 2
    assert home.collection_health(root)["last_success"] == observed[1]["last_success"]


def test_one_bad_reply_costs_only_its_own_role_and_is_tried_again_another_day(tmp_path):
    root = make_workspace(tmp_path)
    publish(root, [candidate(number, ago=number) for number in range(1, 4)])

    class OneBad(FakeEvaluator):
        bad = 1

        def evaluate(self, evidence):
            self.calls.append(evidence)
            if len(self.calls) <= self.bad:
                raise RuntimeError("Synthetic bad reply")
            return Evaluation(assessment="promising", reason="A plausible match.")

    fake = OneBad()
    auto_evaluation.after_collection(root, evaluator=fake, now=NOW)
    ledger = auto_evaluation.evaluations(root)
    assert len(fake.calls) == 3 and (ledger["status"], ledger["failure"]) == ("complete", None)
    # Not again the same day, and only the failed role on the next.
    auto_evaluation.after_collection(root, evaluator=fake, now=NOW)
    assert len(fake.calls) == 3
    auto_evaluation.after_collection(root, evaluator=fake, now=NOW + timedelta(days=1))
    assert len(fake.calls) == 4 and fake.calls[3] == fake.calls[0]


def test_two_bad_replies_in_a_row_end_the_batch(tmp_path):
    root = make_workspace(tmp_path)
    publish(root, [candidate(number, ago=number) for number in range(1, 5)])
    fake = FakeEvaluator(fail=True)
    auto_evaluation.after_collection(root, evaluator=fake, now=NOW)
    ledger = auto_evaluation.evaluations(root)
    assert len(fake.calls) == 2 and ledger["status"] == "partial"
    assert ledger["failure"]["reason"] == "provider_error"


def test_a_few_unreadable_sites_are_counted_not_raised_as_a_problem():
    summary = RunSummary(run_id="run", started_at="2035-08-10")
    summary.sources_succeeded, summary.sources_failed = 3, 1
    progress = collection._progress(summary, "completed")
    assert (progress["failed"], progress["failure"]) == (1, None)
    summary.sources_succeeded = 0
    unreachable = collection._progress(summary, "failed")["failure"]
    assert unreachable["reason"] == "bad_source" and "internet connection" in unreachable["message"]
    assert unreachable["actions"] == ["retry"]
    assert collection._progress(summary, "paused")["failure"] is None


@pytest.mark.parametrize("http_status", [200, 401, 429, 503])
def test_collection_and_evaluation_failures_are_independent(tmp_path, monkeypatch, http_status):
    from student_workspace.agent.provider import ProviderError

    root = make_workspace(tmp_path)
    feed = local_collection_feed(tmp_path, root, monkeypatch)
    if http_status == 200:
        feed.write_text('{"opportunities": []}', encoding="utf-8")
    elif http_status == 503:
        feed.unlink()

    class RateLimited(FakeEvaluator):
        def evaluate(self, evidence):
            raise ProviderError(
                "Synthetic failure", http_status, retry_after=12 if http_status == 429 else None
            )

    monkeypatch.setattr(auto_evaluation, "OpportunityEvaluator", lambda _root: RateLimited())
    evaluated = Event()
    evaluate = auto_evaluation._evaluate

    def observed(*args):
        evaluate(*args)
        evaluated.set()

    monkeypatch.setattr(auto_evaluation, "_evaluate", observed)
    with section(root) as app:
        app.post("/collection")
        assert collection._jobs[root.resolve()].finished.wait(10)
        if http_status != 503:
            assert evaluated.wait(10)
        status = app.get("/collection")
        dashboard = app.get("/home")
        if http_status == 503:
            assert status["status"] == "failed"
            assert status["failure"]["reason"] == "bad_source"
            assert status["evaluation"]["status"] is None
        elif http_status == 200:
            assert status["status"] == "completed"
            assert status["failure"]["reason"] == "empty_result"
            assert status["evaluation"]["failure"] is None
        else:
            assert status["status"] == "completed"
            assert status["failure"] is None
            assert status["evaluation"]["status"] == "partial"
            problem = status["evaluation"]["failure"]
            assert problem["reason"] == ("provider_error" if http_status == 429 else "sign_in_expired")
            assert problem["retry_after"] == (12 if http_status == 429 else None)
            assert dashboard["evaluation_failure"] == problem
            assert dashboard["items"]


def test_cli_pauses_without_replacing_saved_exports_when_parent_closes_stdin(tmp_path, monkeypatch):
    root = make_workspace(tmp_path)
    local_collection_feed(tmp_path, root, monkeypatch)
    publish(root, [candidate(1)])
    manifest = default_manifest_path(root)
    saved = manifest.read_bytes()
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-m",
            "opportunity_discovery.cli",
            "--workspace",
            str(root),
            "run",
            "--app-progress",
            "--force",
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=15,
    )
    assert result.returncode == 4, result.stderr
    assert manifest.read_bytes() == saved
    assert not (manifest.parent.parent / "data" / "run.lock").exists()


def test_home_and_opportunities_recommended_reconcile_without_reviews_and_deeplink(tmp_path, monkeypatch):
    root = make_workspace(tmp_path)
    monkeypatch.setattr(home, "_default_now", lambda: NOW)
    # 60 fresh synthetic postings, zero imported reviews
    items = [
        candidate(
            i,
            ago=(i % 48) + 1,
            title=f"Hardware Engineering Intern {i}",
            description_excerpt=f"Responsibilities: Build and test board {i}.",
            compensation_text="$50M Series B funding.\n$32/hr",
        )
        for i in range(60)
    ]
    publish(root, items)
    with section(root) as app:
        home_data = app.get("/home")
        rec_page = app.get("/items", view="recommended", window=home_data["window"])
        counts = app.get("/counts", window=home_data["window"])
        assert len(home_data["items"]) == 5
        assert rec_page["total"] == counts["recommended"] == 60
        assert [row["opportunity_id"] for row in rec_page["items"][:5]] == [
            row["opportunity_id"] for row in home_data["items"]
        ]
        # Dirty compensation on stored candidate is sanitized on cards
        assert home_data["items"][0]["compensation_text"] == "$32/hr"
        assert rec_page["items"][0]["compensation_text"] == "$32/hr"

        # Deep link to a role outside page 1 (beyond offset 0..24) still opens
        page2 = app.get("/items", view="recommended", window=home_data["window"], offset=25)
        off_page_id = page2["items"][5]["opportunity_id"]
        assert off_page_id not in {row["opportunity_id"] for row in rec_page["items"]}
        opened = app.get(f"/posting/{off_page_id}", window=home_data["window"])
        assert opened["item"]["opportunity_id"] == off_page_id
        assert opened["location"] == "recommended"

        # State change shows where the role went
        app.post("/add/collected", {"opportunity_id": off_page_id})
        saved_lookup = app.get(f"/posting/{off_page_id}", window=home_data["window"])
        assert saved_lookup["location"] == "active"

        app.post(f"/items/{off_page_id}/actions/wait", {"wait_reason": "Next cycle"})
        waiting_lookup = app.get(f"/posting/{off_page_id}", window=home_data["window"])
        assert waiting_lookup["location"] == "waiting"

        app.post(f"/items/{off_page_id}/actions/delete", {"reason_code": "timing"})
        dismissed_lookup = app.get(f"/posting/{off_page_id}", window=home_data["window"])
        assert dismissed_lookup["location"] == "dismissed"


def test_ai_assessments_apply_to_shared_recommendation_order_keeping_local_visible(tmp_path, monkeypatch):
    root = make_workspace(tmp_path)
    monkeypatch.setattr(home, "_default_now", lambda: NOW)
    first = candidate(1, ago=1, generic_score=8.0, title="First Local Pick")
    second = candidate(2, ago=2, generic_score=5.0, title="Second Local Pick")
    third = candidate(3, ago=3, generic_score=2.0, title="Third Local Pick")
    publish(root, [first, second, third])

    class RankedEvaluator:
        def available(self):
            return True

        def evaluate(self, evidence):
            title = evidence["public_posting"]["title"]
            if title == "First Local Pick":
                return Evaluation(assessment="weak", reason="Weak fit for focus.")
            if title == "Third Local Pick":
                return Evaluation(assessment="promising", reason="Strong fit.")
            return Evaluation(assessment="uncertain", reason="Needs official check.")

    auto_evaluation.after_collection(root, evaluator=RankedEvaluator(), now=NOW)
    with section(root) as app:
        home_ids = [row["opportunity_id"] for row in app.get("/home")["items"]]
        rec_ids = [row["opportunity_id"] for row in app.get("/items", view="recommended")["items"]]
    expected = [third["opportunity_id"], second["opportunity_id"], first["opportunity_id"]]
    assert home_ids == expected
    assert rec_ids == expected


def test_reopening_home_is_read_only_with_unseen_roles_and_drafts(tmp_path, monkeypatch):
    root = make_workspace(tmp_path)
    monkeypatch.setattr(home, "FEW", 1)  # A short list stays in its own period here.
    monkeypatch.setattr(home, "_default_now", lambda: NOW)
    save_settings(root, HomeSettings(freshness="visit"))
    baseline = (NOW - timedelta(hours=12)).isoformat()
    home.mark_visit(root, baseline, now=NOW)
    unseen = candidate(1, ago=2, title="Unseen Synthetic Role")
    publish(root, [unseen])

    def fail(*_args, **_kwargs):
        raise AssertionError("Home visit must not trigger side effects")

    monkeypatch.setattr(collection, "start", fail)
    monkeypatch.setattr(auto_evaluation, "after_collection", fail)

    with section(root) as app:
        company = app.post("/outreach", {"name": "Outreach Org", "watched": True})
        contact = (
            company["contacts"][0]["id"]
            if company.get("contacts")
            else app.post(f"/outreach/{company['id']}/contacts", {"name": "Recruiter"})["contacts"][0]["id"]
        )
        app.post(f"/outreach/{company['id']}/contacts/{contact}/draft", {"body": "Draft text"})
        app.post("/add/drafts", {"text": "Saved posting draft text"})

        before = files(root)
        first_open = app.get("/home")
        second_open = app.get("/home")
        assert files(root) == before
        assert first_open == second_open
        assert [row["opportunity_id"] for row in first_open["items"]] == [unseen["opportunity_id"]]
        assert first_open["baseline"] == baseline
        assert first_open["drafts"] == [{"id": company["id"], "name": "Outreach Org"}]
        assert len(app.get("/add/drafts")) == 1


def test_recommendations_cache_reuses_and_invalidates_on_dismiss_window_and_ledger(tmp_path, monkeypatch):
    root = make_workspace(tmp_path)
    monkeypatch.setattr(home, "FEW", 1)  # A short list stays in its own period here.
    # Both cache stamps embed a minute-resolution clock: web.datetime in
    # _explore_state_stamp and home._default_now in _recommendations_state_stamp.
    # Freeze both to one mutable clock so a wall-clock minute boundary
    # cannot spuriously invalidate the cache mid-test.
    clock = {"now": NOW}
    monkeypatch.setattr(home, "_default_now", lambda: clock["now"])

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            current = clock["now"]
            return current.astimezone(tz) if tz is not None else current.replace(tzinfo=None)

    monkeypatch.setattr(web, "datetime", FrozenDateTime)
    first = candidate(1, ago=2, generic_score=8.0, title="Fresh First Role")
    second = candidate(2, ago=40, generic_score=6.0, title="Earlier Second Role")
    third = candidate(3, ago=120, generic_score=4.0, title="Older Third Role")
    publish(root, [first, second, third])

    calls = 0
    real_run = screening_worker.run

    def counted_recommendations(operation, *args, **kwargs):
        nonlocal calls
        calls += operation == "recommendations"
        return real_run(operation, *args, **kwargs)

    monkeypatch.setattr(screening_worker, "run", counted_recommendations)

    with section(root) as app:
        # /counts, /items?view=recommended (including explicit default window and paging),
        # and /home share one computation.
        counts = app.get("/counts")
        assert counts["recommended"] == counts["home"] == 2
        assert calls == 1

        rec_page = app.get("/items", view="recommended")
        assert rec_page["total"] == 2
        assert [row["opportunity_id"] for row in rec_page["items"]] == [
            first["opportunity_id"],
            second["opportunity_id"],
        ]
        assert app.get("/items", view="recommended", window="3d", offset=1)["items"] == [rec_page["items"][1]]
        home_data = app.get("/home")
        assert [row["opportunity_id"] for row in home_data["items"]] == [
            first["opportunity_id"],
            second["opportunity_id"],
        ]
        assert app.get("/counts")["recommended"] == 2
        assert calls == 1

        # Changing the window computes for that window without returning stale counts.
        counts_7d = app.get("/counts", window="7d")
        assert counts_7d["recommended"] == 3
        assert calls == 2
        assert app.get("/items", view="recommended", window="7d")["total"] == 3
        assert calls == 2

        # Dismissing a role invalidates immediately.
        app.post("/add/collected", {"opportunity_id": first["opportunity_id"]})
        app.post(f"/items/{first['opportunity_id']}/actions/delete", {"reason_code": "timing"})
        after_dismiss_counts = app.get("/counts")
        assert after_dismiss_counts["recommended"] == 1
        assert after_dismiss_counts["dismissed"] == 1
        assert calls == 3
        after_dismiss_items = app.get("/items", view="recommended")
        assert [row["opportunity_id"] for row in after_dismiss_items["items"]] == [second["opportunity_id"]]
        assert calls == 3

        # Evaluation ledger change invalidates immediately and surfaces the new assessment.
        auto_evaluation.after_collection(root, evaluator=FakeEvaluator(), now=NOW)
        after_eval_home = app.get("/home")
        assert calls == 4
        assert after_eval_home["items"][0]["assessment"]["assessment"] == "promising"
        assert app.get("/items", view="recommended")["items"][0]["assessment"]["assessment"] == "promising"
        assert calls == 4

        # Settings, visit baseline, and outreach changes each invalidate.
        app.post(
            "/home/settings",
            {"auto_evaluate": True, "daily_cap": 15, "shortlist_count": 5, "freshness": "7d"},
        )
        assert app.get("/counts")["recommended"] == 2
        assert calls == 5

        home.mark_visit(root, (NOW - timedelta(hours=10)).isoformat(), now=NOW)
        assert app.get("/counts", window="visit")["recommended"] == 0
        assert calls == 6

        app.post("/outreach", {"name": second["organization"], "watched": True})
        assert app.get("/home")["items"][0]["watched"] is True
        assert calls == 7

        # Advancing the frozen minute invalidates even with no state change.
        clock["now"] += timedelta(minutes=1)
        app.get("/home")
        assert calls == 8


def test_for_you_spreads_employers_and_keeps_each_tier_together():
    def row(name, tier=1):
        return {"candidate": {"opportunity_id": name, "organization": name[0]}, "assessment_tier": tier}

    rows = [row("a0", 0), *(row(f"a{n}") for n in range(1, 5)), row("b1"), row("c1", 2)]
    order = [entry["candidate"]["opportunity_id"] for entry in home._spread(rows, 3)]
    assert order == ["a0", "a1", "a2", "b1", "a3", "a4", "c1"]


def test_a_labelled_list_entry_shows_only_what_the_role_is():
    from opportunity_discovery.extraction import work_summary

    entry = "Status: \U0001f525 [CLOSING SOON] Organization: Synthetic Fund Program: Spring Award "
    assert work_summary({"requirements_text": entry + "Type: Scholarship Deadline: May 1"}) == "Scholarship"
    assert work_summary({"requirements_text": entry + "Eligibility: First-year students"}) == (
        "First-year students"
    )


def test_a_quiet_few_days_show_the_newest_earlier_roles(tmp_path, monkeypatch):
    root = make_workspace(tmp_path)
    monkeypatch.setattr(home, "_default_now", lambda: NOW)
    publish(root, [candidate(1, ago=24 * 12)])
    with section(root) as app:
        page = app.get("/home")
        assert (page["window"], len(page["items"])) == ("30d", 1)
        # A period the student picks is kept, even when it is empty.
        assert app.get("/home", window="3d")["items"] == []


def test_roles_in_the_first_listed_interests_come_before_another_colleges_scholarship(tmp_path):
    root = make_workspace(tmp_path)
    set_screening_profile(
        root,
        PROFILE
        | {"opportunity_focus": "early-opportunities", "interest_keywords": ["electronics", "scholarship"]},
    )
    common = {"major_language": None, "class_year_language": None, "requirements_text": None}
    award = {**common, "organization": "Example State University", "engagement_type": "program"}
    publish(
        root,
        [
            candidate(1, title="Freshman Scholarship", **award),
            candidate(2, title="Electronics Intern", **common),
            candidate(3, title="Electronics Discovery Program for First-Year Students", **common),
        ],
    )
    titles = [row["title"] for row in home.dashboard(root, None, now=NOW)["items"]]
    assert titles == [
        "Electronics Discovery Program for First-Year Students",
        "Electronics Intern",
        "Freshman Scholarship",
    ]
