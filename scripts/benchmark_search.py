"""Compare keyword search with keyword plus semantic search on the same queries.

    python scripts/benchmark_search.py
    python scripts/benchmark_search.py --embed-python PATH\\TO\\python.exe

The corpus and queries in search_benchmark.json are synthetic. Keyword results
come from `student_workspace.search`. With --embed-python, passages are also
embedded by fastembed in that interpreter (it downloads the model once), and the
two rankings are combined by reciprocal rank fusion. Nothing is added to the
product: the embedding model and its interpreter stay outside the core.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import subprocess
import tempfile
import time
from collections import Counter
from contextlib import closing
from pathlib import Path
from typing import Any

from student_workspace.context import all_records
from student_workspace.search import StatusRules, find, group_by_file, keyword_passages, open_index
from student_workspace.sources import register_source
from student_workspace.workspace import initialize_workspace

EMBED = """
import json, sys, time
from fastembed import TextEmbedding
request = json.load(sys.stdin)
started = time.perf_counter()
model = TextEmbedding(request["model"])
loaded = time.perf_counter()
passages = [list(map(float, v)) for v in model.passage_embed(request["passages"])]
embedded = time.perf_counter()
queries, seconds = [], []
for query in request["queries"]:
    before = time.perf_counter()
    queries.append(list(map(float, next(iter(model.query_embed(query))))))
    seconds.append(time.perf_counter() - before)
json.dump({"passages": passages, "queries": queries, "load": loaded - started,
           "embed": embedded - loaded, "query": seconds}, sys.stdout)
"""
TOP = 5
FUSION = 60


def build(root: Path, files: dict[str, str]) -> None:
    initialize_workspace(root)
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        if relative.startswith("sources/"):
            register_source(root, relative)


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True)) / (math.hypot(*a) * math.hypot(*b) or 1.0)


def score(results: list[list[dict[str, Any]]], queries: list[list[Any]]) -> dict[str, dict[str, Any]]:
    """Per category: right file first, right file in the first five, and labeling errors."""
    table: dict[str, dict[str, Any]] = {}
    for found, (category, _query, wanted) in zip(results, queries, strict=True):
        row = table.setdefault(
            category, {"queries": 0, "first": 0, "top5": 0, "old_as_current": 0, "returned": 0}
        )
        top = found[:TOP]
        row["queries"] += 1
        row["first"] += bool(top and top[0]["path"] in wanted)
        row["top5"] += any(item["path"] in wanted for item in top)
        row["returned"] += bool(top)
        row["old_as_current"] += sum(
            item["path"].startswith("archive/") and item["status"] == "current-record" for item in top
        )
    return table


def show(name: str, table: dict[str, dict[str, Any]]) -> None:
    print(
        f"\n{name}\n| Queries | Count | Right file first | Right file in first {TOP} | Old shown as current |"
    )
    print("| --- | --- | --- | --- | --- |")
    for category, row in table.items():
        hits = (row["first"], row["top5"]) if category != "missing" else ("-", f"{row['returned']} returned")
        print(f"| {category} | {row['queries']} | {hits[0]} | {hits[1]} | {row['old_as_current']} |")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--data", type=Path, default=Path(__file__).with_name("search_benchmark.json"))
    parser.add_argument("--embed-python", help="an interpreter that has fastembed installed")
    parser.add_argument("--model", default="BAAI/bge-small-en-v1.5")
    args = parser.parse_args()
    data = json.loads(args.data.read_text(encoding="utf-8"))
    queries = data["queries"]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        root = Path(folder).resolve() / "workspace"
        build(root, data["files"])
        started = time.perf_counter()
        db, report = open_index(root)
        first = time.perf_counter() - started
        with closing(db):
            rules = StatusRules(root, all_records(root))
            keyword = [keyword_passages(db, query) for _category, query, _wanted in queries]
            passages = db.execute(
                "SELECT passages.rowid AS id, files.path, files.sha256, files.title, files.superseded,"
                " passages.line, passages.heading, passages.body AS excerpt"
                " FROM passages JOIN files ON files.id = passages.file_id"
            ).fetchall()
        seconds = []
        for _category, query, _wanted in queries:
            started = time.perf_counter()
            find(root, query)
            seconds.append(time.perf_counter() - started)
        print(f"{report['files']} files, {len(passages)} passages; first index {first * 1000:.0f} ms")
        print(f"One search, including the update check: median {statistics.median(seconds) * 1000:.0f} ms")
        show("Keyword", score([group_by_file(rows, rules, 50) for rows in keyword], queries))
        if not args.embed_python:
            return
        request = {
            "model": args.model,
            "passages": [f"{row['title']}\n{row['heading']}\n{row['excerpt']}" for row in passages],
            "queries": [query for _category, query, _wanted in queries],
        }
        completed = subprocess.run(
            [args.embed_python, "-c", EMBED],
            input=json.dumps(request),
            capture_output=True,
            text=True,
            check=True,
        )
        vectors = json.loads(completed.stdout)
        semantic_results, hybrid_results = [], []
        for rows, vector in zip(keyword, vectors["queries"], strict=True):
            similar = [cosine(vector, passage) for passage in vectors["passages"]]
            order = sorted(range(len(passages)), key=lambda i: -similar[i])
            semantic = [passages[i] for i in order]
            fused: Counter[int] = Counter()
            for ranking in (rows, semantic[: max(50, len(rows))]):
                for rank, row in enumerate(ranking):
                    fused[row["id"]] += 1 / (FUSION + rank)  # type: ignore[assignment]
            by_id = {row["id"]: row for row in passages}
            combined = [by_id[identifier] for identifier, _score in fused.most_common()]
            semantic_results.append(group_by_file(semantic, rules, 50))
            hybrid_results.append(group_by_file(combined, rules, 50))
        show(f"Semantic only ({args.model})", score(semantic_results, queries))
        show("Hybrid", score(hybrid_results, queries))
        print(
            f"\nModel load {vectors['load']:.1f} s; embedding all passages {vectors['embed']:.1f} s; "
            f"one query {statistics.median(vectors['query']) * 1000:.0f} ms"
        )
        print("\nFirst five results that differ:")
        pairs = zip(queries, keyword, hybrid_results, strict=True)
        for (category, query, wanted), rows, hybrid in pairs:
            before = any(item["path"] in wanted for item in group_by_file(rows, rules, TOP))
            after = any(item["path"] in wanted for item in hybrid[:TOP])
            if before != after:
                print(f"- {category}: {query!r} {'found only by hybrid' if after else 'lost by hybrid'}")


if __name__ == "__main__":
    main()
