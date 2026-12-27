"""A version as a file: its Typst source, or the PDF compiled from exactly that source.

A download goes to the Downloads folder, and the studio doesn't follow it afterwards.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Literal

from .render import compile_source, export_source
from .store import Studio, StudioError

Format = Literal["pdf", "typ"]
FORMATS: tuple[Format, ...] = ("pdf", "typ")


def build(studio: Studio, version_id: str, kind: Format) -> bytes:
    version = studio.version(version_id)
    source = export_source(studio.render_data(version_id), version["template"])
    return source.encode("utf-8") if kind == "typ" else compile_source(source)


def file_name(studio: Studio, version_id: str, kind: Format) -> str:
    version = studio.version(version_id)
    resume, name = (
        "".join(ch if ch.isalnum() or ch in " ._-" else "-" for ch in part).strip(" .")
        for part in (version["resume_name"], version["name"])
    )
    return f"{resume or 'resume'} {name}.{kind}"


def sent_name(studio: Studio, version_id: str) -> str:
    """What an employer sees the PDF called: whose résumé it is, not which version."""
    name = str(studio.version(version_id)["header"].get("name") or "")
    safe = "".join(ch if ch.isalnum() or ch in " .'-" else " " for ch in name)
    return f"{' '.join(safe.split()).strip(' .')} Resume.pdf".strip()


def write_file(studio: Studio, version_id: str, path: Path, *, replace: bool = False) -> Path:
    """Write a .pdf or .typ to a path the caller names; an existing file needs `replace`."""
    path = Path(path).expanduser().absolute()
    kind = path.suffix.lower().lstrip(".")
    if kind not in FORMATS:
        raise StudioError("name a file that ends in .pdf or .typ")
    if not path.parent.is_dir():
        raise StudioError(f"{path.parent} doesn't exist")
    if path.exists() and not replace:
        raise StudioError(f"{path} already exists; export again with --replace to overwrite it")
    data = build(studio, version_id, kind)  # type: ignore[arg-type]
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return path
