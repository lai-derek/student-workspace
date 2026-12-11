"""Registration with student-workspace: setup hook, skills and the workspace-wide check."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import tempfile
import unittest

from student_workspace.check import check_workspace
from student_workspace.tools import load_manifest, register_tool
from student_workspace.workspace import initialize_workspace, set_up_agent_files

from academic_planning.cli import main
from academic_planning.core import Workspace
from academic_planning.records import initialize

REPO = Path(__file__).parent.parent


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "workspace"
        initialize_workspace(self.root)

    def test_manifest_lists_existing_skills_and_instructions(self):
        manifest = load_manifest(REPO)
        self.assertEqual(manifest["name"], "academic-planning")
        self.assertTrue((REPO / manifest["instructions"]).is_file())
        for skill in manifest["skills"]:
            self.assertTrue((REPO / "skills" / skill / "SKILL.md").is_file(), skill)

    def test_registration_creates_no_records_until_first_use(self):
        before = {path for path in (self.root / "knowledge").rglob("*")}
        result = register_tool(self.root, "academic-planning")
        self.assertIsNone(result["setup"])
        self.assertEqual({path for path in (self.root / "knowledge").rglob("*")}, before)
        self.assertFalse((self.root / "artifacts").exists())
        report = check_workspace(self.root)
        self.assertEqual(report["exit_code"], 0)
        detail = next(item["detail"] for item in report["results"] if item["name"] == "academic-planning")
        self.assertIn("no academic records yet", detail[0])
        workspace = Workspace(self.root)
        self.assertEqual(workspace.not_started()["plans"], {})
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()) as errors:
            self.assertEqual(main(["--workspace", str(self.root), "context"]), 0)
            self.assertEqual(main(["--workspace", str(self.root), "build"]), 1)
        self.assertIn("init", errors.getvalue())
        self.assertFalse((self.root / "knowledge/academics").exists())

    def test_losing_the_academic_record_is_an_error_not_a_fresh_start(self):
        initialize(self.root)
        (self.root / "knowledge/academics/academic.yaml").unlink()
        register_tool(self.root, "academic-planning")
        self.assertEqual(check_workspace(self.root)["exit_code"], 1)

    def test_first_use_initializes_records_and_check_is_current_then_stale(self):
        register_tool(self.root, "academic-planning")
        set_up_agent_files(self.root)  # the student turns on files for outside agents
        initialize(self.root)
        self.assertTrue((self.root / "knowledge/academics/academic.yaml").is_file())
        for skill in ("plan-academics", "audit-academic-planning"):
            self.assertTrue((self.root / ".agents/skills" / skill / "SKILL.md").is_file())
        self.assertIn("## Academic planning", (self.root / "WORKSPACE.md").read_text(encoding="utf-8"))
        self.assertEqual(check_workspace(self.root)["exit_code"], 0)
        Workspace(self.root).build()
        self.assertEqual(check_workspace(self.root)["exit_code"], 0)
        goals = self.root / "knowledge/goals/academic-career.md"
        goals.write_text(goals.read_text(encoding="utf-8") + "\nA changed goal.\n", encoding="utf-8")
        report = check_workspace(self.root)
        self.assertEqual((report["status"], report["exit_code"]), ("stale", 2))
        detail = next(item["detail"] for item in report["results"] if item["name"] == "academic-planning")
        self.assertEqual(len(detail), 1)
        self.assertIn("outputs are out of date", detail[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
