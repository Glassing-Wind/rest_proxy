#!/usr/bin/env python3
"""Replay code citation anchors through isolated embedded text search.

The corpus comes entirely from a pinned Git commit, including when this script
runs in a modified checkout. One-dimensional placeholders satisfy the Lance
schema. Text search never queries these vectors or starts an embedding service.
"""

from __future__ import annotations

import argparse
import ast
import asyncio
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from memory.embedded_runtime import EmbeddedRuntime  # noqa: E402


FIXTURE = ROOT / "benchmarks/multipart_code_cases.json"
HOLDOUT = ROOT / "benchmarks/multipart_code_holdout.json"
PROJECT = "multipart-code"
LIMIT = 5
POOL = 50


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def snapshot(source: Path, revision: str) -> dict[str, str]:
    """Copy only the committed Python blobs, with no workspace or branch switches."""

    def git(*args: str) -> bytes:
        return subprocess.check_output(["git", *args], cwd=ROOT)

    if len(revision) != 40 or not all(c in "0123456789abcdef" for c in revision):
        raise ValueError("Expected a full pinned Git SHA")
    listing = git("ls-tree", "-rz", "--name-only", revision, "memory", "tools/brain", "graphrag_core")
    hashes = {}
    for path in listing.decode().split("\0"):
        if not path.endswith(".py"):
            continue
        data = git("cat-file", "blob", f"{revision}:{path}")
        dest = source / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        hashes[path] = digest(data)
    return hashes


def verified_anchor(source: Path, target: dict) -> str:
    """Confirm the one-based line is in the named symbol in the frozen source."""
    path = (source / target["path"]).resolve(strict=True)
    if not path.is_relative_to(source.resolve()):
        raise ValueError("Anchor must refer to the frozen corpus")
    text = path.read_text(encoding="utf-8")
    line = target["line"]
    if not any(
        isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        and node.name == target["symbol"]
        and node.lineno <= line <= node.end_lineno
        for node in ast.walk(ast.parse(text))
    ):
        raise ValueError(f"Anchor outside symbol: {target}")
    anchor = text.split("\n")[line - 1].strip()
    if not anchor:
        raise ValueError(f"Empty anchor: {target}")
    return anchor


def rank(rows: list[dict], target: dict, anchor: str) -> int | None:
    """An overlapping or partial boundary line is insufficient evidence."""
    for position, row in enumerate(rows, 1):
        if row["file_path"] != target["path"]:
            continue
        meta = row["metadata"]
        if not meta["start_line"] <= target["line"] <= meta["end_line"]:
            continue
        body = row["content"].removeprefix(f"// File: {row['file_path']}\n")
        lines = body.split("\n")
        index = target["line"] - meta["start_line"]
        if index < len(lines) and lines[index].strip() == anchor:
            return position
    return None


def citation(row: dict) -> dict:
    meta = row["metadata"]
    return {
        "ref_id": row["ref_id"],
        "path": row["file_path"],
        "start": meta["start_line"],
        "end": meta["end_line"],
        "sha256": meta["content_sha256"],
    }


async def evaluate(runtime: EmbeddedRuntime, source: Path, case: dict) -> dict:
    """Issue paired real searches before consulting any expected answers."""
    args = (PROJECT, case["query"], "text")
    baseline = await runtime.search(*args, LIMIT, multipart=False)
    selected = await runtime.search(*args, LIMIT, multipart=True)
    pool = await runtime.search(*args, POOL, multipart=False)
    refs = {row["ref_id"] for row in pool}
    for rows in (baseline, selected):
        if len(rows) > LIMIT or len({r["ref_id"] for r in rows}) != len(rows):
            raise ValueError(f"Invalid citation budget or duplicate for {case['id']}")
        if any(row["ref_id"] not in refs for row in rows):
            raise ValueError(f"Result outside the candidate pool for {case['id']}")
    targets = []
    for target in case["targets"]:
        anchor = verified_anchor(source, target)
        targets.append(
            {
                **target,
                "anchor_sha256": digest(anchor.encode()),
                "baseline": rank(baseline, target, anchor),
                "multipart": rank(selected, target, anchor),
                "pool": rank(pool, target, anchor),
            }
        )
    return {
        "id": case["id"],
        "targets": targets,
        "pool_size": len(pool),
        "pool_head": [row["ref_id"] for row in pool[:LIMIT]],
        "pool_sha256": digest(json.dumps([citation(row) for row in pool], sort_keys=True).encode()),
        "baseline": [citation(row) for row in baseline],
        "multipart": [citation(row) for row in selected],
    }


def summarize(cases: list[dict]) -> dict:
    """Report paired gains and losses even when the aggregate is unchanged."""
    targets = [(case["id"], target) for case in cases for target in case["targets"]]
    totals = {
        "questions": len(cases),
        "targets": len(targets),
        "baseline_changed_at_50": [
            case["id"] for case in cases if [r["ref_id"] for r in case["baseline"]] != case["pool_head"]
        ],
        "order_changed": [case["id"] for case in cases if case["baseline"] != case["multipart"]],
    }
    for mode in ("baseline", "multipart", "pool"):
        totals[mode] = {
            "hits": sum(t[mode] is not None for _, t in targets),
            "complete": sum(all(t[mode] is not None for t in case["targets"]) for case in cases),
        }
    for label, found, missed in (("gained", "multipart", "baseline"), ("lost", "baseline", "multipart")):
        totals[label] = [
            {"id": case_id, "path": t["path"], "line": t["line"]}
            for case_id, t in targets
            if t[found] is not None and t[missed] is None
        ]
    return totals


async def benchmark(directory: Path, *, holdout: bool = False) -> dict:
    raw = (HOLDOUT if holdout else FIXTURE).read_bytes()
    fixture = json.loads(raw)
    source = directory / "src"
    hashes = snapshot(source, fixture["revision"])
    runtime = EmbeddedRuntime(str(directory / "state"), dimension=1)

    async def placeholders(texts: list[str]) -> list[list[float]]:
        return [[1.0] for _ in texts]

    try:
        owner = await runtime._get_owner()
        await owner.index(str(source), PROJECT, sorted(hashes), embed=placeholders, encoder_id="text-only")
        publication = await runtime.overview(PROJECT)
        cases = [await evaluate(runtime, source, c) for c in fixture["cases"]]
    finally:
        await runtime.close()

    return {
        "revision": fixture["revision"],
        "fixture_sha256": digest(raw),
        "corpus_sha256": digest(json.dumps(hashes, sort_keys=True).encode()),
        "versions": {name: version(name) for name in ("tree-sitter-language-pack", "lancedb", "ladybug")},
        "files": len(hashes),
        "chunks": publication["retrieval"]["chunks"],
        "mode": "text",
        "limit": LIMIT,
        "pool_limit": POOL,
        "summary": {
            "all": summarize(cases),
            "multipart": summarize([c for c in cases if len(c["targets"]) > 1]),
            "controls": summarize([c for c in cases if len(c["targets"]) == 1]),
        },
        "cases": cases,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--holdout", action="store_true", help="Use the separate reserved code fixture")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="multipart-code-") as directory:
        report = asyncio.run(benchmark(Path(directory), holdout=args.holdout))
    args.output.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"], sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
