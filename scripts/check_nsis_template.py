"""Fail when Tauri's own NSIS template has changed since desktop/nsis/installer.nsi was copied from it.

    python scripts/check_nsis_template.py

The Tauri command line pinned in desktop/package-lock.json bundles one tauri-bundler version.
This downloads that version's template from crates.io and compares its SHA-256 with the one
recorded in desktop/nsis/upstream.json. After a Tauri upgrade that changes the template, merge
the upstream changes into desktop/nsis/installer.nsi (keeping the parts marked "Student
Workspace:") and record the new version and hash.
"""

from __future__ import annotations

import hashlib
import io
import json
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop"
TEMPLATE = "src/bundle/windows/nsis/installer.nsi"
AGENT = {"User-Agent": "student-workspace-template-check"}


def fetch(url: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=AGENT)) as response:
        return bytes(response.read())


def bundler_version(cli_version: str) -> str:
    """The tauri-bundler version a tauri-cli release depends on (always pinned with `=`)."""
    url = f"https://crates.io/api/v1/crates/tauri-cli/{cli_version}/dependencies"
    for dependency in json.loads(fetch(url))["dependencies"]:
        if dependency["crate_id"] == "tauri-bundler":
            return str(dependency["req"]).lstrip("=^~ ")
    raise SystemExit(f"tauri-cli {cli_version} lists no tauri-bundler dependency")


def upstream_template(version: str) -> bytes:
    crate = fetch(f"https://static.crates.io/crates/tauri-bundler/tauri-bundler-{version}.crate")
    with tarfile.open(fileobj=io.BytesIO(crate), mode="r:gz") as archive:
        member = archive.extractfile(f"tauri-bundler-{version}/{TEMPLATE}")
        if member is None:
            raise SystemExit(f"tauri-bundler {version} has no {TEMPLATE}")
        return member.read()


def main() -> int:
    lock = json.loads((DESKTOP / "package-lock.json").read_text(encoding="utf-8"))
    cli_version = lock["packages"]["node_modules/@tauri-apps/cli"]["version"]
    recorded = json.loads((DESKTOP / "nsis" / "upstream.json").read_text(encoding="utf-8"))
    version = bundler_version(cli_version)
    digest = hashlib.sha256(upstream_template(version)).hexdigest()
    if (version, digest) != (recorded["tauri-bundler"], recorded["sha256"]):
        raise SystemExit(
            f"Tauri's NSIS template changed: @tauri-apps/cli {cli_version} uses tauri-bundler {version} "
            f"(template {digest}), but desktop/nsis/installer.nsi was copied from tauri-bundler "
            f"{recorded['tauri-bundler']} ({recorded['sha256']}). Merge the upstream changes, then "
            "update desktop/nsis/upstream.json."
        )
    print(f"NSIS template matches tauri-bundler {version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
