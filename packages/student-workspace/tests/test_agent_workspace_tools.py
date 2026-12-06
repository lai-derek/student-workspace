from __future__ import annotations

import codecs
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from student_workspace.agent import ToolContext
from student_workspace.agent.workspace_tools import declare
from student_workspace.state import WorkspaceStateError

TOOLS = {tool.name: tool for tool in declare().tools}
DRAFT = "applications/example/drafts/essay.md"
NOTE = "knowledge/evidence.md"


@dataclass
class Run:
    root: Path
    events: list[str] = field(default_factory=list)
    proposals: list[tuple[str, bytes | None, bytes]] = field(default_factory=list)

    def mark(self) -> None:
        self.events.append("untrusted")

    def clean(self, value: str) -> str:
        self.events.append("clean")
        return value.replace("unredacted", "[redacted]")

    def propose(self, path: str, original: bytes | None, proposed: bytes) -> dict[str, Any]:
        self.events.append("proposal")
        self.proposals.append((path, original, proposed))
        return {"path": path, "summary": ["unredacted"]}

    def invoke(self, tool: str, **arguments: Any) -> Any:
        return TOOLS[tool].invoke(
            ToolContext(self.root, {}, self.mark, self.propose, fail_record, self.clean), arguments
        )

    def file(self, path: str, content: bytes) -> Path:
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return target


def fail_record(tool: str, path: str, record: dict[str, Any]) -> dict[str, Any]:
    pytest.fail("file tools must not make record proposals")


@pytest.fixture
def run(tmp_path: Path) -> Run:
    return Run(tmp_path / "workspace")


def patch(*lines: str) -> str:
    return "\n".join(("*** Begin Patch", *lines, "*** End Patch", ""))


def test_declarations() -> None:
    assert {name: tool.tier for name, tool in TOOLS.items()} == {
        "read_file": "read",
        "search_workspace": "read",
        "apply_patch": "review",
    }
    for tool in TOOLS.values():
        Draft202012Validator.check_schema(tool.parameters)
        assert tool.parameters["type"] == "object" and not tool.parameters["additionalProperties"]
        assert set(tool.parameters["required"]) == set(tool.parameters["properties"])
    assert "*** Begin Patch" in declare().instructions


def test_read_paginates_and_cleans_text(run: Run) -> None:
    run.file(NOTE, b"First\r\nunredacted\r\nThird\r\n" + b"x" * 700)
    first = run.invoke("read_file", path=NOTE, offset=2, limit=2)
    assert first == {
        "path": NOTE,
        "lines": [
            {"line": 2, "text": "[redacted]", "truncated": False},
            {"line": 3, "text": "Third", "truncated": False},
        ],
        "next_offset": 4,
    }
    assert run.events[0] == "untrusted"
    last = run.invoke("read_file", path=NOTE, offset=first["next_offset"], limit=None)
    assert last["next_offset"] is None
    assert last["lines"] == [{"line": 4, "text": "x" * 500, "truncated": True}]


def test_search_matches_clean_literal_text_only_in_allowed_files(run: Run) -> None:
    run.file(NOTE, b"First\nUNREDACTED example [run]\nexample RUN\n")
    run.file(DRAFT, b"unredacted example [run]\n")
    run.file("applications/example/application.json", b"example [run]")
    run.file("applications/example/submissions/answer.md", b"example [run]")
    run.file("applications/example/raw-posting.txt", b"example [run]")
    run.file("knowledge/private/settings.md", b"example [run]")
    run.file("sources/import/example.md", b"example [run]")
    result = run.invoke("search_workspace", query="EXAMPLE [RUN]", path=None, limit=None)
    assert result == {
        "matches": [
            {"path": NOTE, "line": 2, "text": "UNREDACTED example [run]", "truncated": False},
            {"path": DRAFT, "line": 1, "text": "[redacted] example [run]", "truncated": False},
        ],
        "truncated": False,
    }
    assert run.events[0] == "untrusted"
    assert run.invoke("search_workspace", query="unredacted", path=DRAFT)["matches"] == []
    assert (
        run.invoke("search_workspace", query="example", path="applications")["matches"]
        == result["matches"][1:]
    )
    assert run.invoke("search_workspace", query="example", limit=1)["truncated"] is True


def test_patch_stages_multiple_files_and_preserves_exact_originals(run: Run) -> None:
    original = codecs.BOM_UTF16_LE + "Heading\r\nOld\r\nKeep\nLast".encode("utf-16-le")
    target = run.file(DRAFT, original)
    new = "applications/example/drafts/new.txt"
    result = run.invoke(
        "apply_patch",
        patch=patch(
            f"*** Update File: {DRAFT}",
            "@@ Heading",
            "-Old",
            "+New",
            " Keep",
            "@@",
            " Last",
            "+Closing",
            "*** End of File",
            f"*** Add File: {new}",
            "+A draft",
            "+",
            "+With a blank line",
        ),
    )
    expected = codecs.BOM_UTF16_LE + "Heading\r\nNew\r\nKeep\nLast\r\nClosing".encode("utf-16-le")
    assert run.proposals == [(DRAFT, original, expected), (new, None, b"A draft\n\nWith a blank line\n")]
    assert result == {"proposals": [{"path": path, "summary": ["[redacted]"]} for path in (DRAFT, new)]}
    assert run.events[:2] == ["untrusted", "clean"]
    assert target.read_bytes() == original
    assert not (run.root / new).exists()


def test_patch_supports_existing_loose_application_drafts(run: Run) -> None:
    run.file("applications/group/example/application.json", b"managed fixture")
    path = "applications/group/example/essay.md"
    target = run.file(path, b"old\n")
    run.invoke("apply_patch", patch=patch(f"*** Update File: {path}", "@@", "-old", "+new"))
    assert run.proposals == [(path, b"old\n", b"new\n")]
    assert target.read_bytes() == b"old\n"


def test_patch_pure_insertion_hunk_appends(run: Run) -> None:
    original = b"first\nlast\n"
    target = run.file(NOTE, original)
    run.invoke(
        "apply_patch",
        patch=patch(f"*** Update File: {NOTE}", "@@", "+appended", "@@", "-first", "+updated"),
    )
    assert run.proposals == [(NOTE, original, b"updated\nlast\nappended\n")]
    assert target.read_bytes() == original


@pytest.mark.parametrize(
    "later",
    [
        (f"*** Update File: {DRAFT}", "@@", "-missing", "+replacement"),
        (f"*** Add File: {DRAFT}", "+overwrite"),
        (f"*** Delete File: {DRAFT}",),
        (f"*** Update File: {DRAFT}", "*** Move to: applications/example/drafts/other.md"),
        ("*** Add File: knowledge/new.md", "+New note"),
        ("*** Update File: knowledge/EVIDENCE.md", "@@", "-same", "+duplicate"),
        ("*** Update File: applications/example/application.json", "@@", "-same", "+managed"),
        (f"*** Update File: {DRAFT}", "@@", "-same", "+same"),
        (f"*** Update File: {DRAFT}", "@@", "-same", "+new", "*** End of File"),
    ],
)
def test_patch_rejects_entire_call_when_later_change_is_invalid(run: Run, later: tuple[str, ...]) -> None:
    good = run.file(NOTE, b"same\n")
    bad = run.file(DRAFT, b"same\nlast\n")
    with pytest.raises(WorkspaceStateError):
        run.invoke("apply_patch", patch=patch(f"*** Update File: {NOTE}", "@@", "-same", "+first", *later))
    assert run.proposals == []
    assert good.read_bytes() == b"same\n"
    assert bad.read_bytes() == b"same\nlast\n"


def test_patch_requires_unambiguous_context(run: Run) -> None:
    run.file(NOTE, b"Same\nUnique\nSame\n")
    with pytest.raises(WorkspaceStateError, match="ambiguous"):
        run.invoke("apply_patch", patch=patch(f"*** Update File: {NOTE}", "@@", "-Same", "+New"))
    assert not run.proposals
    run.invoke(
        "apply_patch", patch=patch(f"*** Update File: {NOTE}", "@@", "-Same", "+New", "*** End of File")
    )
    assert run.proposals[0][2] == b"Same\nUnique\nNew\n"


def test_patch_matches_redacted_context_and_keeps_original_bytes(run: Run) -> None:
    original = b"Contact: unredacted\nOld line\n"
    run.file(NOTE, original)
    with pytest.raises(WorkspaceStateError, match="does not match"):
        run.invoke(
            "apply_patch",
            patch=patch(f"*** Update File: {NOTE}", "@@", " Contact: unredacted", "-Old line", "+New line"),
        )
    run.invoke(
        "apply_patch",
        patch=patch(f"*** Update File: {NOTE}", "@@", " Contact: [redacted]", "-Old line", "+New line"),
    )
    assert run.proposals == [(NOTE, original, b"Contact: unredacted\nNew line\n")]


@pytest.mark.parametrize(
    "path",
    [
        "../other.md",
        "/knowledge/evidence.md",
        "knowledge/../outside.md",
        r"knowledge\evidence.md",
        "knowledge/evidence.md:stream",
        "knowledge/COM1.txt",
        "knowledge/evidence.md.",
        "knowledge//evidence.md",
        ".student-workspace/settings.txt",
        "knowledge/.credentials.md",
        "knowledge/api-key.txt",
        "knowledge/PersonalDetails.txt",
        "knowledge/AGENTS.md",
        "knowledge/generated/note.md",
        "applications/example/drafts/submissions/letter.md",
        "applications/example/drafts/rawForm.txt",
        "applications/example/generated/letter.md",
        "applications/example/application.json",
    ],
)
def test_path_guards_apply_to_read_and_patch(run: Run, path: str) -> None:
    run.file(NOTE, b"safe\n")
    with pytest.raises(WorkspaceStateError):
        run.invoke("read_file", path=path)
    with pytest.raises(WorkspaceStateError):
        run.invoke("apply_patch", patch=patch(f"*** Update File: {path}", "@@", "-safe", "+unsafe"))
    assert run.proposals == []


@pytest.mark.parametrize(
    "path",
    [
        "knowledge/credentials.txt",
        "knowledge/APIKey.txt",
        "knowledge/generated/note.md",
        "knowledge/WORKSPACE.md",
        "applications/example/application.json",
        "applications/example/drafts/raw-form.txt",
        "applications/example/drafts/submissions/answer.md",
        ".student-workspace/connection.txt",
    ],
)
def test_existing_protected_text_cannot_be_read_searched_or_patched(run: Run, path: str) -> None:
    protected = run.file(path, b"synthetic protected text\n")
    with pytest.raises(WorkspaceStateError):
        run.invoke("read_file", path=path)
    with pytest.raises(WorkspaceStateError):
        run.invoke(
            "apply_patch", patch=patch(f"*** Update File: {path}", "@@", "-synthetic protected text", "+new")
        )
    assert run.invoke("search_workspace", query="protected")["matches"] == []
    assert run.proposals == [] and run.events == []
    assert protected.read_bytes() == b"synthetic protected text\n"


@pytest.mark.parametrize(
    "path", ["knowledge/AUTOMATED.md", "knowledge/CATALOG.md", "knowledge/note.ai-123456789abc.md"]
)
def test_patch_rejects_generated_workspace_text(run: Run, path: str) -> None:
    protected = run.file(path, b"generated\n")
    with pytest.raises(WorkspaceStateError, match="generated workspace text"):
        run.invoke("apply_patch", patch=patch(f"*** Update File: {path}", "@@", "-generated", "+edited"))
    assert run.proposals == []
    assert protected.read_bytes() == b"generated\n"


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("read_file", {"path": []}),
        ("read_file", {"path": NOTE, "offset": True}),
        ("read_file", {"path": NOTE, "limit": 201}),
        ("read_file", {"path": NOTE, "limit": "1"}),
        ("read_file", {"path": NOTE, "extra": False}),
        ("search_workspace", {"query": 5}),
        ("search_workspace", {"query": "test", "path": False}),
        ("search_workspace", {"query": "test", "limit": 1.0}),
        ("apply_patch", {"patch": {"text": "test"}}),
    ],
)
def test_server_rejects_bad_argument_types_and_limits(run: Run, tool: str, arguments: dict[str, Any]) -> None:
    with pytest.raises(WorkspaceStateError):
        run.invoke(tool, **arguments)
    assert run.events == []


def assert_link_blocked(run: Run, path: str) -> None:
    with pytest.raises(WorkspaceStateError):
        run.invoke("read_file", path=path)
    with pytest.raises(WorkspaceStateError):
        run.invoke("apply_patch", patch=patch(f"*** Update File: {path}", "@@", "-secret", "+update"))
    assert run.invoke("search_workspace", query="secret")["matches"] == []
    assert run.events == []


def test_hardlink_is_blocked(run: Run, tmp_path: Path) -> None:
    target = tmp_path / "outside.md"
    target.write_bytes(b"secret\n")
    (run.root / "knowledge").mkdir(parents=True)
    os.link(target, run.root / NOTE)
    assert_link_blocked(run, NOTE)


def test_symlink_is_blocked(run: Run, tmp_path: Path) -> None:
    target = tmp_path / "outside.md"
    target.write_bytes(b"secret\n")
    (run.root / "knowledge").mkdir(parents=True)
    try:
        (run.root / NOTE).symlink_to(target)
    except OSError as exc:
        if sys.platform == "win32" and exc.winerror == 1314:
            pytest.skip("creating a symlink requires Windows Developer Mode or administrator privileges")
        raise
    assert_link_blocked(run, NOTE)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows directory junction")
def test_junction_root_and_intermediate_directory_are_blocked(run: Run, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "evidence.md").write_bytes(b"secret\n")
    run.root.mkdir()
    junction = run.root / "knowledge"
    subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(junction), str(outside)], check=True, capture_output=True
    )
    assert_link_blocked(run, NOTE)
    junction.rmdir()
    junction.mkdir()
    subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(junction / "nested"), str(outside)], check=True, capture_output=True
    )
    assert_link_blocked(run, "knowledge/nested/evidence.md")


def test_large_and_invalid_text_are_refused(run: Run) -> None:
    run.file(NOTE, b"x" * 256_001)
    with pytest.raises(WorkspaceStateError, match="size limit"):
        run.invoke("read_file", path=NOTE)
    run.file(NOTE, b"\xff\x01")
    with pytest.raises(WorkspaceStateError, match="UTF-8"):
        run.invoke("read_file", path=NOTE)
    assert run.invoke("search_workspace", query="x")["matches"] == []
