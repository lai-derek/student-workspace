import json
from pathlib import Path
import tempfile
import unittest

import yaml
from student_workspace.changes import confirm, propose, set_autosave, undo
from student_workspace.context import overview, topic
from student_workspace.state import WorkspaceStateError
from student_workspace.tools import register_tool

from academic_planning import interface
from academic_planning.core import PlanningError, Workspace
from academic_planning.plans import PLANS_PATH, prepare_plan
from academic_planning.records import demo

PACKAGE = Path(__file__).parents[1]


class PlanFixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "student"
        demo(self.root)
        register_tool(self.root, "academic-planning", run_setup=False)

    def payload(self, **overrides):
        return {
            "id": "exchange",
            "title": "Exchange semester",
            "kind": "study-abroad",
            "status": "tentative",
            "term": "Fall 2032",
            "statement": "I'm planning to go abroad in fall 2032.",
            **overrides,
        }

    def propose(self, **overrides):
        return propose(
            self.root, "academic-planning", "save-plan", self.payload(**overrides)
        )

    def save(self, **overrides):
        change = self.propose(**overrides)
        return confirm(self.root, change["change_id"], reply="yes")

    def edit_abroad(self, **changes):
        path = self.root / "knowledge/academics/abroad.yaml"
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        data.update(changes)
        path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


class SavingPlans(PlanFixture):
    def test_tentative_plans_autosave_only_after_opt_in(self):
        self.assertEqual(self.propose()["status"], "proposed")
        set_autosave(self.root, True)
        self.assertEqual(self.propose()["status"], "applied")
        self.assertEqual(self.propose(term="Spring 2033")["status"], "applied")

    def test_commitments_cancellations_and_their_changes_are_confirmed(self):
        set_autosave(self.root, True)
        self.assertEqual(self.propose(status="committed")["status"], "proposed")
        self.assertEqual(self.propose(status="cancelled")["status"], "proposed")
        self.save(status="committed")
        for change in (
            self.propose(),
            self.propose(status="committed", term="Spring 2033"),
            self.propose(status="cancelled"),
        ):
            self.assertEqual(change["status"], "proposed")
        saved = Workspace(self.root)
        saved.load()
        self.assertEqual(saved.plans["exchange"]["status"], "committed")

    def test_the_summary_states_what_changes(self):
        self.save()
        change = self.propose(status="committed", start="2032-09-01", end="2032-12-20")
        for text in ("as committed", "Fall 2032 (2032-09-01 to 2032-12-20)", "It was tentative"):
            self.assertIn(text, change["summary"])

    def test_undo_returns_the_earlier_plan(self):
        self.save()
        change = self.save(status="committed")
        undo(self.root, change["change_id"])
        self.assertEqual(
            topic(self.root, "Exchange semester")["record"]["status"], "tentative"
        )

    def test_other_records_are_not_touched(self):
        folder = self.root / "knowledge"
        before = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}
        self.save()
        after = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}
        added = set(after) - set(before)
        self.assertEqual(added, {self.root / PLANS_PATH})
        self.assertEqual({p: after[p] for p in before}, before)

    def test_invalid_plans_are_refused(self):
        for overrides in (
            {"id": None},
            {"id": "../escape"},
            {"status": "maybe"},
            {"kind": "vacation"},
            {"title": " "},
            {"title": 4},
            {"statement": ""},
            {"term": None},
            {"term": "Fall"},
            {"term": "Michaelmas 2032"},
            {"start": "2032-09-01"},
            {"start": "2032-12-20", "end": "2032-09-01"},
            {"start": "soon", "end": "later"},
            {"aliases": "exchange"},
            {"aliases": [1]},
            {"notes": 5},
            {"source_refs": ["sources/missing.md"]},
            {"source_refs": ["../outside.md"]},
            {"extra": True},
        ):
            with self.subTest(overrides), self.assertRaises(WorkspaceStateError):
                self.propose(**overrides)
        self.assertFalse((self.root / PLANS_PATH).exists())

    def test_dates_can_replace_a_term(self):
        change = self.save(term=None, start="2032-09-01", end="2032-12-20")
        self.assertIn("2032-09-01 to 2032-12-20", change["summary"])

    def test_unknown_changes_are_refused(self):
        with self.assertRaises(PlanningError):
            interface.prepare_change(self.root, "delete-plan", {})
        with self.assertRaises(PlanningError):
            prepare_plan(self.root, {"id": "exchange"})


class ReadingPlans(PlanFixture):
    def test_check_and_context_report_plans_and_stay_current(self):
        Workspace(self.root).build()
        self.save()
        result = Workspace(self.root).check()
        self.assertFalse(result["outputs_stale"])
        context = Workspace(self.root).context("abroad")
        self.assertEqual(context["plans"]["exchange"]["status"], "tentative")

    def test_a_plan_and_abroad_record_for_different_terms_are_reported(self):
        self.save()
        self.assertEqual(Workspace(self.root).check()["plan_notes"], [])
        self.edit_abroad(term="Spring 2033")
        notes = Workspace(self.root).check()["plan_notes"]
        self.assertEqual(len(notes), 1)
        self.assertIn("Fall 2032", notes[0])
        self.assertIn("Spring 2033", notes[0])
        self.save(status="cancelled")
        self.assertEqual(Workspace(self.root).check()["plan_notes"], [])

    def test_a_damaged_plans_file_is_an_error(self):
        path = self.root / PLANS_PATH
        for text in (
            "{",
            '{"schema_version": "9", "records": {}}',
            '{"schema_version": "1.0", "records": {"a": {"title": "x"}}}',
        ):
            path.write_text(text, encoding="utf-8")
            with self.subTest(text), self.assertRaises(PlanningError):
                Workspace(self.root).check()
            unavailable = overview(self.root)["unavailable"]
            self.assertEqual([row["tool"] for row in unavailable], ["academic-planning"])


class Records(PlanFixture):
    def test_destinations_resolve_by_code_and_label(self):
        for name in ("EXB", "Example Host B", "abroad/exb"):
            record = topic(self.root, name)["record"]
            self.assertEqual(record["id"], "academic-planning/abroad/exb")
            self.assertIn("access", record["details"])

    def test_the_abroad_record_links_its_evidence(self):
        result = topic(self.root, "study abroad")
        self.assertEqual(result["record"]["details"]["term"], "Fall 2032")
        self.assertTrue(result["evidence"])
        self.assertTrue(all(row["exists"] for row in result["evidence"]))

    def test_superseded_evidence_is_passed_on_with_its_scope(self):
        reference = Workspace(self.root).load()[1]["preference_source"]
        self.edit_abroad(
            research_updates=[
                {
                    "id": "update-1",
                    "as_of": "2031-11-01",
                    "topic": "Host order",
                    "summary": "Host B is first.",
                    "source_refs": [reference],
                    "supersedes": [{"scope": "The host order", "source_refs": [reference]}],
                }
            ]
        )
        Workspace(self.root).check()
        self.assertEqual(
            interface.records(self.root)["superseded"],
            [{"path": reference.partition("#")[0], "scope": "The host order", "by": "update-1"}],
        )
        row = topic(self.root, "abroad")["evidence"][0]
        self.assertEqual(row["superseded_for"], ["The host order"])

    def test_records_without_abroad_or_plans(self):
        (self.root / "knowledge/academics/abroad.yaml").unlink()
        identifiers = {row["id"] for row in interface.records(self.root)["records"]}
        self.assertEqual(identifiers, {"record", "goals"})

    def test_an_abroad_record_alone_is_not_a_plan(self):
        result = overview(self.root)
        self.assertEqual(result["plans"], [])
        self.assertIn(
            "academic-planning/abroad", {row["id"] for row in result["topics"]}
        )

    def test_a_plan_is_listed_with_its_term_and_status(self):
        self.save(aliases=["going abroad"])
        row = overview(self.root)["plans"][0]
        self.assertEqual((row["status"], row["summary"]), ("tentative", "Fall 2032"))
        result = topic(self.root, "going abroad")
        self.assertIn(
            "knowledge/academics/abroad.yaml", [e["path"] for e in result["evidence"]]
        )
        saved = json.loads((self.root / PLANS_PATH).read_text(encoding="utf-8"))
        self.assertEqual(set(saved["records"]), {"exchange"})


if __name__ == "__main__":
    unittest.main()
