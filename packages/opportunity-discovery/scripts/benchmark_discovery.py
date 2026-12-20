"""Reproducible synthetic benchmark for screening, local search and skill counting (0.20 P0).

    python scripts/benchmark_discovery.py --sizes 1000 5000 10000 --output report.json
    python scripts/benchmark_discovery.py --sizes 5000 --profile-run screen_cold

Everything is generated from a fixed seed: postings, the screening profile and the search
filters. No network, model or private data is used. Generating the fixtures is never timed.

Scenarios (local CPU time in this process; no browser or server latency):

- screen_cold: `screen_collection` on a new workspace (nothing screened yet).
- screen_unchanged: the same collection again; every finding is carried forward.
- screen_1pct: 1% of postings changed since the last screening.
- screen_profile: the profile changed; every posting is screened again.
- local_search: `finder.local_search` over the roles, warm.
- skills: `skills.in_results` over the same roles as search results, warm.

Each cold run uses a new workspace and a new collection in the same Python process, so the
interpreter and imports are warm; it is not a cold process start. Medians and p95 are given
with their run counts. Cloud timings never stand in for native Windows measurements.
"""

from __future__ import annotations

import argparse
import cProfile
import hashlib
import json
import platform
import pstats
import random
import statistics
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from student_workspace.workspace import initialize_workspace

from opportunity_discovery import finder, skills
from opportunity_discovery.screening import screen_collection, set_screening_profile

SEED = 20261220
TITLES = (
    "Analog Design Intern",
    "Hardware Test Intern",
    "Firmware Engineering Intern",
    "PCB Layout Intern",
    "Research Assistant",
    "Mechanical Design Intern",
    "Software Engineer Intern",
    "Data Analyst Intern",
    "Senior Analog Engineer",
    "Process Engineering Co-op",
)
PLACES = (
    "Pasadena, CA",
    "Los Angeles, CA",
    "Irvine, CA",
    "Austin, TX",
    "Remote",
    "Boston, MA",
    "Seattle, WA",
)
REQUIREMENTS = (
    "Requirements:\nPython\nPCB design in Altium\nPreferred: SPICE simulation",
    "Qualifications:\nC and C++\nOscilloscopes and logic analyzers\nNice to have: Verilog",
    "Must be enrolled as an undergraduate majoring in Electrical Engineering.\nMATLAB preferred",
    "Requirements:\nSoldering\nEmbedded firmware on microcontrollers\nGit",
    "Bachelor's degree required. 5+ years of analog circuit design experience.",
    "",
)
# The synthetic demo profile the test suite uses; nothing personal.
PROFILE = json.loads(
    (Path(__file__).resolve().parents[1] / "tests/fixtures/demo/screening-profile.json").read_text("utf-8")
)


def postings(count: int, seed: int = SEED, *, generation: int = 0) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    rows = []
    for index in range(count):
        title = rng.choice(TITLES)
        rows.append(
            {
                "opportunity_id": f"opp_{index:032x}",
                "title": title,
                "organization": f"Synthetic Employer {index % 997}",
                "canonical_url": f"https://synthetic.invalid/jobs/{index}",
                "active": True,
                "engagement_type": "internship" if "Intern" in title or "Co-op" in title else "job",
                "career_stage": "student" if "Intern" in title else "unknown",
                "required_degree": "unknown",
                "location_text": rng.choice(PLACES),
                "requirements_text": rng.choice(REQUIREMENTS),
                "description_excerpt": f"{title} on analog boards and test fixtures, revision {generation}.",
                "season": rng.choice(("summer-2027", "fall-2027", "unknown")),
            }
        )
    return rows


def _export(folder: Path, candidates: list[dict[str, Any]]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    payload = "".join(json.dumps(candidate, sort_keys=True) + "\n" for candidate in candidates).encode()
    (folder / "candidates.jsonl").write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    manifest = {"generation_id": digest, "files": [{"filename": "candidates.jsonl", "sha256": digest}]}
    path = folder / "export_manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return path


def _workspace(base: Path, name: str) -> Path:
    root = base / name
    initialize_workspace(root)
    (root / "opportunities").mkdir(exist_ok=True)
    set_screening_profile(root, PROFILE)
    return root


def _timed(work: Callable[[], Any]) -> tuple[float, Any]:
    started = time.perf_counter()
    result = work()
    return (time.perf_counter() - started) * 1000, result


def _summary(samples: list[float]) -> dict[str, Any]:
    ordered = sorted(samples)
    p95 = (
        ordered[min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))] if len(ordered) >= 20 else None
    )
    return {
        "runs": len(samples),
        "median_ms": round(statistics.median(samples), 2),
        "p95_ms": round(p95, 2) if p95 is not None else None,
        "min_ms": round(ordered[0], 2),
        "max_ms": round(ordered[-1], 2),
    }


def run_size(base: Path, count: int, *, cold_runs: int, warm_runs: int) -> dict[str, Any]:
    rows = postings(count)
    results: dict[str, Any] = {"postings": count}
    cold, unchanged, changed, profile_change = [], [], [], []
    for run in range(cold_runs):
        root = _workspace(base, f"w{count}-{run}")
        manifest = _export(base / f"e{count}-{run}", rows)
        took, first = _timed(lambda root=root, manifest=manifest: screen_collection(root, manifest))
        cold.append(took)
        took, again = _timed(lambda root=root, manifest=manifest: screen_collection(root, manifest))
        unchanged.append(took)
        assert again["carried_forward"] == count, again
        edited = [dict(row) for row in rows]
        for index in range(0, count, 100):  # 1% changed
            edited[index]["description_excerpt"] += " Updated."
        moved = _export(base / f"m{count}-{run}", edited)
        took, partial = _timed(lambda root=root, moved=moved: screen_collection(root, moved))
        changed.append(took)
        assert partial["updated"] == len(range(0, count, 100)), partial
        changed_profile = {
            **PROFILE,
            "interest_keywords": [*(PROFILE.get("interest_keywords") or []), "radio"],
        }
        set_screening_profile(root, changed_profile)
        took, full = _timed(lambda root=root, moved=moved: screen_collection(root, moved))
        profile_change.append(took)
        assert full["updated"] == count, full
        results.setdefault("screen_counts", first)
    results["screen_cold"] = _summary(cold)
    results["screen_unchanged"] = _summary(unchanged)
    results["screen_1pct"] = _summary(changed)
    results["screen_profile"] = _summary(profile_change)
    corpus = finder.Corpus(roles=rows)
    filters = finder.Filters(location="Los Angeles", interests=["analog", "pcb"], kinds=["role"])
    search = [_timed(lambda: finder.local_search(filters, corpus))[0] for _ in range(warm_runs)]
    results["local_search"] = _summary(search)
    found = finder.local_search(filters, corpus)
    role_results = [finder.role_result(row, origin="collected") for row in rows]
    counted = [_timed(lambda: skills.in_results(role_results))[0] for _ in range(warm_runs)]
    results["skills"] = _summary(counted)
    summary = skills.in_results(role_results)
    results["checks"] = {
        "search_results": len(found.get("results", [])),
        "skills_usable": summary["usable"],
        "skills_top": [(entry["skill"], entry["roles"]) for entry in summary["skills"]],
    }
    return results


def environment() -> dict[str, Any]:
    try:
        sha = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False
        ).stdout.strip()
    except OSError:
        sha = "unknown"
    return {
        "revision": sha or "unknown",
        "python": platform.python_version(),
        "platform": platform.platform(),
        "processor": platform.processor() or platform.machine(),
        "seed": SEED,
        "note": "Synthetic postings; local CPU time in one process. Windows only when run there.",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sizes", type=int, nargs="+", default=[1000, 5000])
    parser.add_argument("--cold-runs", type=int, default=5)
    parser.add_argument("--warm-runs", type=int, default=30)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--profile-run", choices=["screen_cold", "local_search", "skills"])
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix="discovery-bench-") as temporary:
        base = Path(temporary)
        if args.profile_run:
            count = args.sizes[0]
            rows = postings(count)
            root = _workspace(base, "profile")
            manifest = _export(base / "profile-export", rows)
            work: Callable[[], Any] = {
                "screen_cold": lambda: screen_collection(root, manifest),
                "local_search": lambda: finder.local_search(
                    finder.Filters(location="Los Angeles", interests=["analog", "pcb"], kinds=["role"]),
                    finder.Corpus(roles=rows),
                ),
                "skills": lambda: skills.in_results(
                    [finder.role_result(r, origin="collected") for r in rows]
                ),
            }[args.profile_run]
            profiler = cProfile.Profile()
            profiler.runcall(work)
            pstats.Stats(profiler, stream=sys.stdout).sort_stats("cumulative").print_stats(25)
            return 0
        report = {
            "environment": environment(),
            "sizes": [
                run_size(
                    base, size, cold_runs=args.cold_runs if size <= 5000 else 3, warm_runs=args.warm_runs
                )
                for size in args.sizes
            ],
        }
    text = json.dumps(report, indent=2)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
