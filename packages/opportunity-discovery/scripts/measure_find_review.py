"""How much Find's review sends to the model: one pass (Stage 1) against two passes (Stage 2).

Synthetic roles only, no network and no model: it builds the exact payloads `find_review` would
send for N roles, with requirements text of a typical posting's length, and prints their size in
characters and an estimate in tokens (characters / 4). Model time can't be measured without a
live call; the payload size is what drives it.

    python scripts/measure_find_review.py [--roles 300]
"""

from __future__ import annotations

import argparse
import json
import time

from opportunity_discovery import find_review
from opportunity_discovery.finder import Filters

REQUIREMENTS = (
    "Currently pursuing a degree in Electrical Engineering or a related field. Experience with "
    "oscilloscopes and bench equipment. Familiarity with Python or MATLAB for test automation. "
    "Preferred: PCB layout in Altium or KiCad, analog circuit design coursework, soldering. "
) * 2


def _role(index: int) -> dict:
    return {
        "id": f"opp_{index:016x}",
        "kind": "role",
        "title": f"Hardware Test Intern {index}",
        "employer": f"Synthetic Labs {index % 37}",
        "opening": "listed",
        "via": "description" if index % 7 else "explore-area",
        "matched": {"keyword": bool(index % 5)},
        "requirements_text": REQUIREMENTS,
        "evidence": {"work": {"value": "Designs bench instruments for analog test. " * 4}},
        "fit": {"supported": ["Oscilloscopes", "Python"], "missing": ["Altium"]},
        "facts": {
            "role_type": "intern",
            "fields": ["hardware"],
            "location": "Torrance, CA",
            "metro": "Los Angeles",
            "pay": "$30/hour" if index % 3 else None,
            "opening": "listed",
            "term": "summer 2027",
            "age_days": index % 45,
            "experience": ["Bench Synth"],
        },
    }


class Recorder:
    def __init__(self, two_pass: bool) -> None:
        self.sizes: list[tuple[str, int]] = []
        if not two_pass:
            self.skim = None  # type: ignore[assignment]

    def available(self) -> bool:
        return True

    def skim(self, entries):  # type: ignore[no-untyped-def]
        self.sizes.append(("skim", len(json.dumps(entries, ensure_ascii=False))))
        return {"read": []}, {}

    def review(self, evidence, feedback=None):  # type: ignore[no-untyped-def]
        self.sizes.append(("read", len(json.dumps(evidence, ensure_ascii=False))))
        return {"verdict": "", "matches": [], "also_consider": []}, {"model": "measure"}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--roles", type=int, default=300)
    count = parser.parse_args().roles
    roles = [_role(index) for index in range(count)]
    filters = Filters(
        location="Los Angeles", interests=["hardware"], engagement=["internship"], kinds=["role"]
    )
    for label, two_pass in (("Stage 1, one pass", False), ("Stage 2, two passes", True)):
        recorder = Recorder(two_pass)
        started = time.perf_counter()
        result = find_review.review(roles, filters, recorder, {}, request="hardware internship near LA")
        elapsed = (time.perf_counter() - started) * 1000
        total = sum(size for _step, size in recorder.sizes)
        steps = ", ".join(f"{step} {size:,} chars" for step, size in recorder.sizes)
        print(
            f"{label}: {count} roles, {len(result['reviewed'])} read in full, {result['calls']} calls; "
            f"{steps}; total {total:,} chars (about {total // 4:,} input tokens); app work {elapsed:.1f} ms"
        )


if __name__ == "__main__":
    main()
