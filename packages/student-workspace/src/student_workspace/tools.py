"""Tool registration, generated instructions and skill pointers.

Every package ships inside the app: its Python code in the app's Python, and its
skills, docs, schemas, config and scripts in `packages/<name>/` beside it. The
workspace records only each tool's name, options and data version, so nothing in
it names the program's folder.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import subprocess
import sys
from importlib import metadata as importlib_metadata
from importlib.resources import files
from pathlib import Path, PurePosixPath
from types import ModuleType
from typing import Any

from . import __version__
from .state import (
    STATE_DIR,
    WorkspaceStateError,
    atomic_json,
    atomic_text,
    read_json,
    require_object,
    require_workspace,
)

MANIFEST_NAME = "student-workspace-tool.json"
MANIFEST_SCHEMA_VERSION = "1.0"
CORE_TOOL = "student-workspace"
POINTER_ROOTS = (".agents/skills", ".claude/skills")
GENERATED_STATE = f"{STATE_DIR}/generated.json"
_NAME = re.compile(r"[a-z][a-z0-9-]{0,63}")
_SKILL = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
_BEGIN = "<!-- student-workspace:begin {name} -->"
_END = "<!-- student-workspace:end {name} -->"
ToolRow = tuple[dict[str, Any], Path, dict[str, Any] | None, str | None]
_BLOCK = re.compile(
    r"<!-- student-workspace:begin (?P<name>[a-z][a-z0-9-]*) -->\n.*?"
    r"<!-- student-workspace:end (?P=name) -->\n?",
    re.S,
)
WORKSPACE_HEADER = """# Student Workspace

Keep personal material in this workspace. The app rewrites only the generated
blocks below; text you add outside them is preserved.

"""


def _portable(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value or "\\" in value:
        raise WorkspaceStateError(f"{label} must be a forward-slash relative path")
    path = PurePosixPath(value.rstrip("/"))
    if path.is_absolute() or any(part in {"", ".", ".."} or ":" in part for part in path.parts):
        raise WorkspaceStateError(f"{label} must stay inside its base folder: {value}")
    return value


def _command(value: Any, label: str) -> list[str] | None:
    if value is None:
        return None
    if not isinstance(value, list) or not value or not all(isinstance(part, str) and part for part in value):
        raise WorkspaceStateError(f"{label} must be a non-empty string array or null")
    return value


def load_manifest(tool_dir: Path) -> dict[str, Any]:
    """Read and validate a tool's `student-workspace-tool.json`."""
    path = Path(tool_dir) / MANIFEST_NAME
    try:
        manifest = require_object(json.loads(path.read_text(encoding="utf-8")), MANIFEST_NAME)
    except (OSError, json.JSONDecodeError) as exc:
        raise WorkspaceStateError(f"could not read tool manifest {path}: {exc}") from exc
    if manifest.get("schema_version") != MANIFEST_SCHEMA_VERSION:
        raise WorkspaceStateError(f"{path}: schema_version must be {MANIFEST_SCHEMA_VERSION}")
    allowed = {
        "schema_version",
        "name",
        "display_name",
        "package",
        "owned_paths",
        "protected_paths",
        "sqlite_files",
        "check_command",
        "setup_command",
        "setup_options",
        "instructions",
        "skills",
    }
    if set(manifest) - allowed:
        raise WorkspaceStateError(f"{path}: unknown fields {sorted(set(manifest) - allowed)}")
    name = manifest.get("name")
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise WorkspaceStateError(f"{path}: name must be lowercase letters, digits and hyphens")
    for key in ("display_name", "package"):
        if not isinstance(manifest.get(key), str) or not manifest[key].strip():
            raise WorkspaceStateError(f"{path}: {key} must be a non-empty string")
    for key in ("owned_paths", "protected_paths", "sqlite_files"):
        values = manifest.setdefault(key, [])
        if not isinstance(values, list):
            raise WorkspaceStateError(f"{path}: {key} must be an array")
        for index, value in enumerate(values):
            _portable(value, f"{key}[{index}]")
    manifest["check_command"] = _command(manifest.get("check_command"), "check_command")
    manifest["setup_command"] = _command(manifest.get("setup_command"), "setup_command")
    options = manifest.setdefault("setup_options", [])
    if not isinstance(options, list):
        raise WorkspaceStateError(f"{path}: setup_options must be an array")
    for index, option in enumerate(options):
        option = require_object(option, f"setup_options[{index}]")
        if (
            set(option) != {"name", "label", "args", "default"}
            or not isinstance(option["name"], str)
            or not _NAME.fullmatch(option["name"])
            or not isinstance(option["label"], str)
            or _command(option["args"], f"setup_options[{index}].args") is None
            or not isinstance(option["default"], bool)
        ):
            raise WorkspaceStateError(f"{path}: setup_options[{index}] needs name, label, args and default")
    instructions = manifest.setdefault("instructions", None)
    if instructions is not None:
        _portable(instructions, "instructions")
    skills = manifest.setdefault("skills", [])
    if not isinstance(skills, list) or not all(isinstance(s, str) and _SKILL.fullmatch(s) for s in skills):
        raise WorkspaceStateError(f"{path}: skills must be an array of skill folder names")
    return manifest


# Extra folders holding `<name>/student-workspace-tool.json`, searched before the app's own
# packages. For tests and development only; the app never sets it.
PACKAGES_ENV = "STUDENT_WORKSPACE_PACKAGES"
DATA_ENTRY_POINTS = "student_workspace.data"


def app_folder() -> Path | None:
    """The installed app's folder (holding `python/` and `packages/`), or None when run from source."""
    folder = Path(sys.base_prefix).resolve().parent
    return folder if (folder / "packages" / CORE_TOOL / MANIFEST_NAME).is_file() else None


def packages_root() -> Path:
    """`packages/` in the installed app, or in the source checkout when run from source."""
    app = app_folder()
    return app / "packages" if app else Path(__file__).resolve().parents[3]


def package_dir(name: str) -> Path:
    for extra in os.environ.get(PACKAGES_ENV, "").split(os.pathsep):
        if extra and (Path(extra) / name / MANIFEST_NAME).is_file():
            return Path(extra) / name
    return packages_root() / name


def app_packages() -> list[str]:
    """Every package the app includes, the core first."""
    root = packages_root()
    names = sorted(path.parent.name for path in root.glob(f"*/{MANIFEST_NAME}"))
    return sorted(names, key=lambda name: name != CORE_TOOL)


def python_command() -> list[str]:
    """The app's own Python.

    `-B` keeps it from writing bytecode into the program folder; `-s` keeps packages a separate
    Python installed in the user's profile from loading into the app.
    """
    return [sys.executable, "-s", "-B"]


def resolve_command(command: list[str], workspace: Path, extra: list[str] | None = None) -> list[str]:
    """A manifest command: arguments for the app's Python, such as `-m package.cli check {workspace}`."""
    arguments = [part.replace("{workspace}", str(workspace)) for part in command]
    return [*python_command(), *arguments, *(extra or [])]


def hidden_window() -> dict[str, Any]:
    """subprocess keyword arguments that keep a child from opening a console window on Windows."""
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}


def installed_version(package: str) -> str:
    try:
        return importlib_metadata.version(package)
    except importlib_metadata.PackageNotFoundError as exc:
        raise WorkspaceStateError(f"package {package} is not installed in this environment") from exc


def data_module(name: str) -> ModuleType | None:
    """A package's data module: `migrations()` lists its data migrations and `migrate(root)` runs them."""
    for entry in importlib_metadata.entry_points(group=DATA_ENTRY_POINTS):
        if entry.name == name:
            module = entry.load()
            return module if isinstance(module, ModuleType) else None
    return None


def data_version(name: str) -> int:
    """The data version a package's code expects: the length of its migration list."""
    module = data_module(name)
    return len(module.migrations()) if module else 0


def registered_tools(root: Path) -> list[ToolRow]:
    """Each registered tool as (record, folder, manifest or None, error or None)."""
    root, metadata = require_workspace(root)
    rows: list[ToolRow] = []
    for record in metadata.get("tools", []):
        folder = package_dir(str(record.get("name")))
        try:
            rows.append((record, folder, load_manifest(folder), None))
        except WorkspaceStateError as exc:
            rows.append((record, folder, None, str(exc)))
    return rows


def _write_metadata_tools(root: Path, tools: list[dict[str, Any]]) -> None:
    path = root / STATE_DIR / "workspace.json"
    metadata = read_json(path, {})
    metadata["tools"] = tools
    # The newest app that wrote data versions, named when an older app refuses the workspace.
    metadata["app_version"] = __version__
    atomic_json(path, metadata)


def register_tool(
    root: Path,
    name: str,
    *,
    options: tuple[str, ...] = (),
    run_setup: bool = True,
    agent_instructions: bool = True,
) -> dict[str, Any]:
    """Record one of the app's packages in workspace.json, run its setup hook and refresh instructions.

    A newly registered tool starts at its current data version. Registering it again keeps the
    recorded version, which only the migration step moves.
    """
    root, metadata = require_workspace(root)
    manifest = load_manifest(package_dir(name))
    installed_version(manifest["package"])
    known = {option["name"]: option for option in manifest["setup_options"]}
    unknown = set(options) - set(known)
    if unknown:
        raise WorkspaceStateError(f"unknown setup options for {manifest['name']}: {sorted(unknown)}")
    earlier = next((item for item in metadata.get("tools", []) if item.get("name") == manifest["name"]), None)
    version = earlier.get("data_version") if earlier else data_version(manifest["name"])
    record = {"name": manifest["name"], "options": sorted(options), "data_version": version}
    tools = [item for item in metadata.get("tools", []) if item.get("name") != manifest["name"]]
    tools.append(record)
    tools.sort(key=lambda item: (item.get("name") != CORE_TOOL, str(item.get("name"))))
    _write_metadata_tools(root, tools)
    setup: dict[str, Any] | None = None
    if run_setup and manifest["setup_command"]:
        extra = [arg for option in options for arg in known[option]["args"]]
        command = resolve_command(manifest["setup_command"], root, extra)
        completed = subprocess.run(command, capture_output=True, text=True, check=False, **hidden_window())
        setup = {"exit_code": completed.returncode, "output": (completed.stdout + completed.stderr).strip()}
        if completed.returncode != 0:
            raise WorkspaceStateError(f"{manifest['name']} setup failed: {setup['output'][-2000:]}")
    refresh = (
        refresh_workspace(root, create_instructions=False)
        if agent_instructions
        else {"created": [], "updated": [], "warnings": []}
    )
    return {"tool": record, "setup": setup, **refresh}


def register_app_packages(root: Path, *, options: dict[str, tuple[str, ...]] | None = None) -> list[str]:
    """Register every package the app includes that the workspace doesn't list yet."""
    _root, metadata = require_workspace(root)
    listed = {item.get("name") for item in metadata.get("tools", [])}
    added = []
    for name in app_packages():
        if name not in listed:
            register_tool(root, name, options=(options or {}).get(name, ()))
            added.append(name)
    return added


def unregister_tool(root: Path, name: str) -> dict[str, Any]:
    root, metadata = require_workspace(root)
    tools = [item for item in metadata.get("tools", []) if item.get("name") != name]
    if len(tools) == len(metadata.get("tools", [])):
        raise WorkspaceStateError(f"tool is not registered: {name}")
    _write_metadata_tools(root, tools)
    return refresh_workspace(root)


DEFAULT_PYTHON = r"Student Workspace\App\python\python.exe"
DEFAULT_PACKAGES = r"Student Workspace\App\packages"


def shown_python() -> str:
    """The app's Python for instructions, without the Windows user's name when it's in its default place."""
    python = Path(sys.executable)
    local = os.environ.get("LOCALAPPDATA")
    if local and os.path.normcase(str(python)) == os.path.normcase(str(Path(local) / DEFAULT_PYTHON)):
        return "$env:LOCALAPPDATA\\" + DEFAULT_PYTHON
    return str(python)


def shown_packages() -> str:
    """The app's package files for instructions, shown the same way as its Python."""
    folder = packages_root()
    local = os.environ.get("LOCALAPPDATA")
    if local and os.path.normcase(str(folder)) == os.path.normcase(str(Path(local) / DEFAULT_PACKAGES)):
        return "$env:LOCALAPPDATA\\" + DEFAULT_PACKAGES
    return str(folder)


def _commands_section() -> str:
    python = shown_python()
    return (
        "## Commands\n\n"
        "The app's command line runs with the app's own Python. In PowerShell:\n\n"
        f'    & "{python}" -m student_workspace.cli COMMAND WORKSPACE\n\n'
        "Below, `student-workspace` stands for that command, and `opdisc` and `academic-planning` "
        "for the same Python with `-m opportunity_discovery.cli` and `-m academic_planning.cli`. "
        "`WORKSPACE` is this folder (`.` when you run them here). Each package's docs, schemas and "
        f"skills are in `{shown_packages()}\\<name>\\`, called `PACKAGES` below. The app keeps this "
        "block current when it moves.\n"
    )


def _core_section() -> str:
    return files("student_workspace").joinpath("workspace-section.md").read_text(encoding="utf-8")


def _tools_section(rows: list[ToolRow]) -> str:
    lines = ["## Installed tools", "", f"Student Workspace {__version__} includes:", ""]
    for record, _folder, manifest, error in rows:
        if manifest is None:
            lines.append(f"- `{record.get('name')}`: manifest unreadable ({error}).")
            continue
        detail = f"- **{manifest['display_name']}**."
        if manifest["owned_paths"]:
            detail += " Owns " + ", ".join(f"`{p}`" for p in manifest["owned_paths"]) + "."
        lines.append(detail)
    return "\n".join(lines) + "\n"


def instruction_blocks(root: Path) -> dict[str, str]:
    """Generated WORKSPACE.md blocks in display order."""
    rows = registered_tools(root)
    blocks = {
        CORE_TOOL: _commands_section() + "\n" + _core_section().rstrip("\n") + "\n\n" + _tools_section(rows)
    }
    for record, folder, manifest, _error in rows:
        if manifest is None or manifest["name"] == CORE_TOOL or not manifest["instructions"]:
            continue
        path = folder / manifest["instructions"]
        try:
            blocks[manifest["name"]] = path.read_text(encoding="utf-8").rstrip("\n") + "\n"
        except OSError as exc:
            raise WorkspaceStateError(f"could not read instructions for {record.get('name')}: {exc}") from exc
    return blocks


def render_workspace_md(existing: str | None, blocks: dict[str, str]) -> str:
    """Replace generated blocks in place, append new ones, drop retired ones."""
    text = existing if existing is not None else WORKSPACE_HEADER
    present: set[str] = set()

    def replace(match: re.Match[str]) -> str:
        name = match["name"]
        present.add(name)
        if name not in blocks:
            return ""
        return f"{_BEGIN.format(name=name)}\n{blocks[name]}{_END.format(name=name)}\n"

    text = _BLOCK.sub(replace, text)
    for name, body in blocks.items():
        if name not in present:
            if text and not text.endswith("\n\n"):
                text = text.rstrip("\n") + "\n\n"
            text += f"{_BEGIN.format(name=name)}\n{body}{_END.format(name=name)}\n"
    return text


def _frontmatter(path: Path) -> tuple[str, str]:
    text = path.read_text(encoding="utf-8")
    match = re.match(r"---\n(.*?)\n---\n", text.replace("\r\n", "\n"), re.S)
    if not match:
        raise WorkspaceStateError(f"skill has no frontmatter: {path}")
    fields = dict(re.findall(r"^([a-z_]+):\s*(.*)$", match[1], re.M))
    name, description = fields.get("name", "").strip(), fields.get("description", "").strip()
    if not name or not description:
        raise WorkspaceStateError(f"skill frontmatter needs name and description: {path}")
    return name, description


def _pointer(root: Path, target: Path, name: str, description: str) -> str:
    try:
        link = "../../../" + target.relative_to(root).as_posix()
    except ValueError:
        link = target.as_posix()
    return (
        f"---\nname: {name}\ndescription: {description}\n---\n\n"
        f"Read and follow [the maintained skill]({link}). Resolve its links relative to that file. "
        "Where it gives separate Codex and Claude Code instructions, use the ones for your agent.\n\n"
        "Student Workspace generates this discovery entry and keeps its link current. "
        "The maintained skill is part of the app; don't change it.\n"
    )


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def refresh_workspace(root: Path, *, create_instructions: bool = True) -> dict[str, Any]:
    """Regenerate WORKSPACE.md blocks and skill pointers from registered tools.

    Generated blocks change only inside their markers, and pointers only while their hash still
    matches generated.json. Without `create_instructions`, no missing file is created.
    """
    root, _metadata = require_workspace(root)
    created: list[str] = []
    updated: list[str] = []
    warnings: list[str] = []

    workspace_md = root / "WORKSPACE.md"
    blocks = instruction_blocks(root)
    if workspace_md.exists():
        existing = workspace_md.read_text(encoding="utf-8")
        if _BLOCK.search(existing) is None:
            warnings.append(
                "WORKSPACE.md has no generated blocks and was left unchanged; "
                "`student-workspace instructions` prints the current blocks"
            )
        else:
            rendered = render_workspace_md(existing, blocks)
            if rendered != existing:
                atomic_text(workspace_md, rendered)
                updated.append("WORKSPACE.md")
    elif create_instructions:
        atomic_text(workspace_md, render_workspace_md(None, blocks))
        created.append("WORKSPACE.md")

    state_path = root / GENERATED_STATE
    state = read_json(state_path, {"schema_version": "1.0", "files": {}})
    previous: dict[str, str] = dict(require_object(state.get("files", {}), "generated files"))
    current: dict[str, str] = {}
    # Pointers for skills that couldn't be read this time stay: their tool may still list them.
    unread_manifest = False
    unread_skills: set[str] = set()
    for _record, folder, manifest, error in registered_tools(root):
        if manifest is None:
            unread_manifest = True
            warnings.append(f"skipped skills for an unreadable tool manifest: {error}")
            continue
        for skill in manifest["skills"]:
            target = folder / "skills" / skill / "SKILL.md"
            if not target.is_file():
                unread_skills.add(skill)
                warnings.append(f"{manifest['name']} lists missing skill {skill}")
                continue
            name, description = _frontmatter(target)
            content = _pointer(root, target, name, description)
            for base in POINTER_ROOTS:
                relative = f"{base}/{skill}/SKILL.md"
                path = root / base / skill / "SKILL.md"
                if relative in current:
                    warnings.append(f"two tools provide skill {skill}; kept the first")
                    continue
                if path.exists():
                    existing_text = path.read_text(encoding="utf-8")
                    if previous.get(relative) != _sha(existing_text):
                        if existing_text != content:
                            warnings.append(f"{relative} is not a generated pointer; left unchanged")
                        continue
                    if existing_text == content:
                        current[relative] = _sha(content)
                        continue
                    updated.append(relative)
                elif not create_instructions:
                    continue  # never create a pointer the student doesn't have
                else:
                    created.append(relative)
                atomic_text(path, content)
                current[relative] = _sha(content)
    for relative, digest in previous.items():
        if relative in current:
            continue
        if unread_manifest or PurePosixPath(relative).parts[-2] in unread_skills:
            current[relative] = digest  # removed only once its tool is read and no longer lists it
            continue
        path = root / relative
        if path.is_file() and _sha(path.read_text(encoding="utf-8")) == digest:
            path.unlink()
            with contextlib.suppress(OSError):
                path.parent.rmdir()
            updated.append(relative)
    atomic_json(state_path, {"schema_version": "1.0", "files": dict(sorted(current.items()))})
    return {"created": created, "updated": updated, "warnings": warnings}
