"""Tools and task instructions modules may declare through student_workspace.agent."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

Tier = Literal["read", "low", "review"]


@dataclass(frozen=True)
class ToolContext:
    root: Path
    focus: dict[str, str]
    mark_untrusted: Callable[[], None]
    propose_file: Callable[[str, bytes | None, bytes], dict[str, Any]]
    propose_record: Callable[[str, str, dict[str, Any]], dict[str, Any]]
    clean_text: Callable[[str], str]
    save_draft: Callable[[str, str], dict[str, Any]] | None = None
    propose_link: Callable[[str], dict[str, Any]] | None = None
    propose_application: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    tier: Tier
    invoke: Callable[[ToolContext, dict[str, Any]], Any]


@dataclass(frozen=True)
class Module:
    tools: tuple[Tool, ...]
    instructions: str = ""
    read_posting: Callable[[Path, str], dict[str, Any]] | None = None
