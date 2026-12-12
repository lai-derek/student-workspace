r"""Build the Student Workspace desktop app: its Python payload, then Setup.exe.

    python scripts/build_release.py --payload-only        # build/payload, then a smoke test
    python scripts/build_release.py --release 0.6.0       # also Setup.exe and the release files

The payload is what the installer puts beside the shell:

- python\: python-build-standalone (pinned below by URL and SHA-256), the dependencies from
  desktop/requirements.lock installed with --require-hashes, then the three packages with
  --no-deps. The interface (frontend/) is built first so the core package includes it. Bytecode
  is precompiled (unchecked-hash, so Python never rewrites it); pip, the standard library's
  tests and the Scripts\*.exe launchers are removed.
- packages\<name>\: each package's manifest, skills, docs, schemas, config and scripts.

The smoke test runs each command line's --version, then `init` and `check` on a synthetic
workspace in a temporary folder, and fails if anything was written into the payload.

A release build also needs Rust, Node.js and the updater's private key in the environment
(TAURI_SIGNING_PRIVATE_KEY and TAURI_SIGNING_PRIVATE_KEY_PASSWORD). It refuses to build while
desktop/tauri.conf.json still has the placeholder updater key, or when the version differs
between the core package, the interface and the desktop shell. It writes to --output (default
dist/): the installer and its .sig, latest.json for the updater, SHA256SUMS.txt and
RELEASE_NOTES.md. GitHub replaces spaces in uploaded file names, so the installer is copied as
Student-Workspace_<version>_x64-setup.exe and latest.json points at that name.

--tauri-config adds a Tauri configuration file on top (for a local test build: a throwaway
updater key and a local updater address). --base-url changes where latest.json says the
installer is. Publishing is done by .github/workflows/release.yml.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ROOT / "packages"
CORE = PACKAGES / "student-workspace"
FRONTEND = ROOT / "frontend"
DESKTOP = ROOT / "desktop"
BUILD = ROOT / "build"
CACHE = BUILD / "cache"
PAYLOAD = BUILD / "payload"
OWNER = "lai-derek"
APP_PACKAGES = ("student-workspace", "opportunity-discovery", "academic-planning")
CLIS = ("student_workspace.cli", "opportunity_discovery.cli", "academic_planning.cli")
# What packages\<name>\ holds: the files the app reads from a package at run time.
PACKAGE_FILES = ("student-workspace-tool.json", "LICENSE")
PACKAGE_FOLDERS = ("skills", "docs", "schemas", "config", "scripts")
PLACEHOLDER_KEY = "PLACEHOLDER-UPDATER-PUBLIC-KEY"

PYTHON_URL = (
    "https://github.com/astral-sh/python-build-standalone/releases/download/20261208/"
    "cpython-3.14.11+20261208-x86_64-pc-windows-msvc-install_only_stripped.tar.gz"
)
PYTHON_SHA256 = "aade01f9a22fdc7a96afed11132b89334676f0e5ce4f57554b3d4bff6080e6a2"
# Flags the shell uses: isolated from the user's Python setup, and no bytecode written.
PYTHON_FLAGS = ("-I", "-B")


def run(command: list[str | Path], **kwargs: object) -> subprocess.CompletedProcess[str]:
    print("+", " ".join(str(part) for part in command), flush=True)
    return subprocess.run([str(part) for part in command], check=True, text=True, **kwargs)  # type: ignore[call-overload]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def versions() -> dict[str, str]:
    """The app version as each part records it; they must all agree."""
    return {
        "packages/student-workspace": tomllib.loads((CORE / "pyproject.toml").read_text(encoding="utf-8"))[
            "project"
        ]["version"],
        "frontend": json.loads((FRONTEND / "package.json").read_text(encoding="utf-8"))["version"],
        "desktop/tauri.conf.json": json.loads((DESKTOP / "tauri.conf.json").read_text(encoding="utf-8"))[
            "version"
        ],
        "desktop/Cargo.toml": tomllib.loads((DESKTOP / "Cargo.toml").read_text(encoding="utf-8"))["package"][
            "version"
        ],
    }


def check_versions(release: str | None) -> str:
    found = versions()
    if len(set(found.values())) != 1:
        raise SystemExit("the app version differs: " + ", ".join(f"{k} {v}" for k, v in found.items()))
    version = next(iter(found.values()))
    if release is not None and release != version:
        raise SystemExit(f"--release {release} isn't the app version, {version}")
    return version


def updater_key(extra_configs: list[Path]) -> str:
    key = json.loads((DESKTOP / "tauri.conf.json").read_text(encoding="utf-8"))["plugins"]["updater"][
        "pubkey"
    ]
    for path in extra_configs:
        extra = json.loads(path.read_text(encoding="utf-8"))
        key = extra.get("plugins", {}).get("updater", {}).get("pubkey", key)
    return str(key)


def check_updater_key(extra_configs: list[Path]) -> None:
    if updater_key(extra_configs).startswith(PLACEHOLDER_KEY):
        raise SystemExit(
            "desktop/tauri.conf.json still has the placeholder updater key; "
            "add the real public key before building a release (see docs/development.md)"
        )


def python_archive() -> Path:
    CACHE.mkdir(parents=True, exist_ok=True)
    archive = CACHE / PYTHON_URL.rsplit("/", 1)[1]
    if not archive.is_file() or sha256(archive) != PYTHON_SHA256:
        print(f"downloading {PYTHON_URL}", flush=True)
        partial = archive.with_suffix(".part")
        with urllib.request.urlopen(PYTHON_URL) as response, partial.open("wb") as stream:
            shutil.copyfileobj(response, stream)
        if sha256(partial) != PYTHON_SHA256:
            partial.unlink()
            raise SystemExit(f"{archive.name} doesn't match its pinned SHA-256")
        os.replace(partial, archive)
    return archive


def build_frontend() -> None:
    npm = shutil.which("npm")
    if npm is None:
        raise SystemExit(
            "npm is needed to build the interface (install Node.js), or pass --no-frontend-build"
        )
    run([npm, "ci", "--no-fund", "--no-audit"], cwd=FRONTEND)
    run([npm, "run", "build"], cwd=FRONTEND)


def tracked_files(package: Path) -> list[str]:
    """Tracked plus not-ignored files under the package: what the next commit would contain."""
    listed = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=package,
        capture_output=True,
        check=True,
    ).stdout.decode("utf-8")
    return sorted(name for name in listed.split("\0") if name and (package / name).is_file())


def copy_package_files(name: str, target: Path) -> int:
    source = PACKAGES / name
    copied = 0
    for relative in tracked_files(source):
        first = relative.split("/", 1)[0]
        if relative in PACKAGE_FILES or first in PACKAGE_FOLDERS:
            destination = target / name / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / relative, destination)
            copied += 1
    return copied


def build_payload(*, frontend: bool) -> Path:
    """Build build/payload/python and build/payload/packages from scratch."""
    started = time.monotonic()
    if PAYLOAD.exists():
        shutil.rmtree(PAYLOAD)
    PAYLOAD.mkdir(parents=True)
    with tarfile.open(python_archive()) as archive:
        archive.extractall(PAYLOAD, filter="data")
    python = PAYLOAD / "python" / "python.exe"
    pip = [python, *PYTHON_FLAGS, "-m", "pip", "--disable-pip-version-check", "--no-input"]
    run([*pip, "install", "--no-deps", "--require-hashes", "-r", DESKTOP / "requirements.lock"])
    if frontend:
        build_frontend()
    if not (CORE / "src" / "student_workspace" / "web" / "static" / "index.html").is_file():
        raise SystemExit("the interface isn't built; run without --no-frontend-build")
    run([*pip, "install", "--no-deps", *(PACKAGES / name for name in APP_PACKAGES)])

    lib = PAYLOAD / "python" / "Lib"
    site = lib / "site-packages"
    for path in [site / "pip", *site.glob("pip-*.dist-info"), lib / "test", lib / "idlelib" / "idle_test"]:
        if path.exists():
            shutil.rmtree(path)
    for launcher in (PAYLOAD / "python" / "Scripts").glob("*.exe"):
        launcher.unlink()
    for cache in list(lib.rglob("__pycache__")):
        shutil.rmtree(cache)
    compiled = subprocess.run(
        [
            str(python),
            *PYTHON_FLAGS,
            "-m",
            "compileall",
            "-q",
            "-j",
            "0",
            "--invalidation-mode",
            "unchecked-hash",
            str(lib),
        ],
        check=False,
    )
    if compiled.returncode:
        print("note: compileall skipped files it couldn't compile (data files named .py)", flush=True)

    copied = sum(copy_package_files(name, PAYLOAD / "packages") for name in APP_PACKAGES)
    files = [path for path in PAYLOAD.rglob("*") if path.is_file()]
    size = sum(path.stat().st_size for path in files)
    print(
        f"payload: {len(files)} files, {size / 1e6:.0f} MB ({copied} package files) "
        f"in {time.monotonic() - started:.0f} s",
        flush=True,
    )
    return PAYLOAD


def snapshot(folder: Path) -> dict[str, tuple[int, int]]:
    return {
        path.relative_to(folder).as_posix(): (path.stat().st_size, path.stat().st_mtime_ns)
        for path in folder.rglob("*")
        if path.is_file()
    }


def smoke_test(payload: Path) -> None:
    """Run the payload's command lines on a synthetic workspace; nothing may be written into it."""
    python = payload / "python" / "python.exe"
    before = snapshot(payload)
    environment = {key: value for key, value in os.environ.items() if key != "STUDENT_WORKSPACE_PACKAGES"}
    with tempfile.TemporaryDirectory(prefix="sw-smoke-") as temporary:
        workspace = Path(temporary) / "Synthetic Workspace"
        for module in CLIS:
            run([python, *PYTHON_FLAGS, "-m", module, "--version"], env=environment, cwd=temporary)
        cli = [python, *PYTHON_FLAGS, "-m", "student_workspace.cli"]
        run([*cli, "init", workspace], env=environment, cwd=temporary)
        result = run(
            [*cli, "--json", "check", workspace], env=environment, cwd=temporary, capture_output=True
        )
        status = json.loads(result.stdout)["status"]
        if status == "error":
            raise SystemExit(f"the workspace check failed on a new workspace:\n{result.stdout}")
    written = {name for name, stat in snapshot(payload).items() if before.get(name) != stat} | (
        before.keys() - snapshot(payload).keys()
    )
    if written:
        raise SystemExit("the smoke test changed the payload: " + ", ".join(sorted(written)[:10]))
    print("smoke test passed", flush=True)


def build_installer(version: str, extra_configs: list[Path]) -> tuple[Path, Path]:
    npm = shutil.which("npm")
    npx = shutil.which("npx")
    if npm is None or npx is None:
        raise SystemExit("Node.js is needed to run the Tauri command line")
    if not os.environ.get("TAURI_SIGNING_PRIVATE_KEY"):
        raise SystemExit("TAURI_SIGNING_PRIVATE_KEY isn't set; the update can't be signed")
    run([npm, "ci", "--no-fund", "--no-audit"], cwd=DESKTOP)
    configs: list[str | Path] = ["--config", "tauri.payload.conf.json"]
    for path in extra_configs:
        configs += ["--config", path.resolve()]
    started = time.monotonic()
    run([npx, "tauri", "build", "--ci", *configs], cwd=DESKTOP)
    print(f"tauri build: {time.monotonic() - started:.0f} s", flush=True)
    bundle = DESKTOP / "target" / "release" / "bundle" / "nsis"
    # Earlier versions' installers stay in the bundle folder until `cargo clean`.
    installer = bundle / f"Student Workspace_{version}_x64-setup.exe"
    if not installer.is_file():
        raise SystemExit(f"tauri build didn't produce {installer}")
    return installer, installer.with_name(installer.name + ".sig")


def release_notes(version: str, setup_name: str, changes: str) -> str:
    base = f"https://github.com/{OWNER}/student-workspace"
    setup = f"{base}/releases/download/{version}/{setup_name}"
    new = changes.strip() + "\n\n" if changes.strip() else ""
    return (
        f"**Install (Windows 10 and 11):** download **[{setup_name}]({setup})** and run it. "
        "It installs for your account only, with no administrator prompt. The installer isn't "
        "code-signed yet, so Windows may say it protected your PC: choose **More info**, then "
        "**Run anyway**.\n\n"
        "**Update:** the app offers new versions itself (Updates → Check for updates).\n\n"
        f"{new}"
        "The other files are for the app's updater (`latest.json` and the `.sig` signature) "
        "and for checking downloads (`SHA256SUMS.txt`).\n"
    )


def write_release(version: str, installer: Path, signature: Path, output: Path, base_url: str) -> None:
    output.mkdir(parents=True, exist_ok=True)
    setup_name = f"Student-Workspace_{version}_x64-setup.exe"
    shutil.copy2(installer, output / setup_name)
    shutil.copy2(signature, output / f"{setup_name}.sig")
    changes_file = ROOT / "docs" / "releases" / f"{version}.md"
    changes = changes_file.read_text(encoding="utf-8") if changes_file.is_file() else ""
    latest = {
        "version": version,
        "notes": f"Student Workspace {version}",
        "pub_date": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "platforms": {
            "windows-x86_64": {
                "signature": signature.read_text(encoding="utf-8").strip(),
                "url": f"{base_url.rstrip('/')}/{setup_name}",
            }
        },
    }
    (output / "latest.json").write_text(json.dumps(latest, indent=2) + "\n", encoding="utf-8")
    sums = "".join(
        f"{sha256(output / name)}  {name}\n" for name in (setup_name, f"{setup_name}.sig", "latest.json")
    )
    (output / "SHA256SUMS.txt").write_text(sums, encoding="utf-8")
    (output / "RELEASE_NOTES.md").write_text(release_notes(version, setup_name, changes), encoding="utf-8")
    print(f"wrote release files to {output}: {setup_name} ({installer.stat().st_size / 1e6:.0f} MB)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--release", help="the app version being released, e.g. 0.6.0")
    parser.add_argument("--payload-only", action="store_true", help="build and smoke-test the payload only")
    parser.add_argument("--no-frontend-build", action="store_true", help="reuse the interface already built")
    parser.add_argument("--no-smoke-test", action="store_true", help="skip the payload's smoke test")
    parser.add_argument(
        "--tauri-config", type=Path, action="append", default=[], help="extra Tauri configuration file"
    )
    parser.add_argument("--base-url", help="where latest.json says the installer is (default: the release)")
    parser.add_argument("--output", type=Path, default=ROOT / "dist", help="where the release files go")
    args = parser.parse_args(argv)
    if not args.payload_only and not args.release:
        parser.error("pass --release VERSION, or --payload-only")
    if sys.platform != "win32":
        parser.error("the app is built on Windows")

    version = check_versions(args.release)
    if not args.payload_only:
        check_updater_key(args.tauri_config)
    payload = build_payload(frontend=not args.no_frontend_build)
    if not args.no_smoke_test:
        smoke_test(payload)
    if args.payload_only:
        return 0
    installer, signature = build_installer(version, args.tauri_config)
    base_url = args.base_url or f"https://github.com/{OWNER}/student-workspace/releases/download/{version}"
    write_release(version, installer, signature, args.output.resolve(), base_url)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
