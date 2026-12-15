"""Run an opt-in Rust gap pass over existing and independently frozen code pools."""

import argparse
import asyncio
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from collections import Counter

if __package__:
    from .benchmark_rust_rerank import live, PROJECTS, ARCHIVE, verify, score
else:
    from benchmark_rust_rerank import live, PROJECTS, ARCHIVE, verify, score

from graphrag_core.selective_rust import fill_code

FRESH = ("fresh", "fresh_python")


async def capture(name, repo, directory, artifact):
    if not directory.is_dir() or directory.resolve().is_relative_to(live.ROOT):
        raise ValueError("Use a private temporary directory outside this repository")
    with artifact.open("rb") as f:
        fingerprint = hashlib.file_digest(f, "sha256").hexdigest()
    if fingerprint != live.ARTIFACT_SHA:
        raise ValueError("Model drift")
    samples = []

    async def save(runtime, audit, project, source, case, arms):
        samples.append(
            dict(
                id=case["id"],
                rows=arms["pool"],
                head=arms["baseline"],
                anchors=[live.anchor_line(project, source, t) for t in case["targets"]],
            )
        )

    with TemporaryDirectory() as work:
        result = await live.benchmark(name, repo, fingerprint, Path(work), [], observe=save)
    with (directory / f"{name}.jsonl").open("x") as out:
        for item in samples:
            print(json.dumps(item, allow_nan=False), file=out)
    (directory / f"{name}.json").write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")


def run_project(name, directory):
    fresh = name in FRESH
    reference = json.loads(((directory if fresh else ARCHIVE) / f"{name}.json").read_bytes())
    revision, hashes, questions = live.fixtures(name)
    if (revision, hashes) != (reference["revision"], reference["fixture_sha256"]):
        raise ValueError("Fixture changed")
    out = {}
    raw = (directory / f"{name}.jsonl").read_text().splitlines()
    for line, question, frozen in zip(raw, questions, reference["cases"], strict=True):
        sample = json.loads(line)
        pool = verify(sample, question, frozen)
        query = question["query"]
        by_id = {r["ref_id"]: r for r in pool}
        current = frozen["results"]
        head = sample["head"] if "head" in sample else [by_id[k] for k in live.ids(current["baseline"])]
        if [live.citation(r) for r in head] != current["baseline"]:
            raise ValueError("Anchored citations differ")
        observer = live.HybridHead(5)
        observer.observe(live.ids(current["vector"]), live.ids(current["text"]))
        selected = live.anchored_replay(query, head, pool, protected=observer.protected_refs, recover=True)
        if [live.citation(r) for r in selected] != current["multipart"]:
            raise ValueError("Selector replay differs")
        arms = {}
        for mode, rows in (("default", head), ("multipart", selected)):
            arms[mode] = score(rows, frozen, sample["anchors"])
        for arm, native in (("rules", False), ("selective", True)):
            result, receipt = fill_code(query, selected, head, pool, observer.protected_refs, native=native)
            ids = live.ids(result)
            if (
                ids[:2] != live.ids(selected)[:2]
                or len(set(ids) & set(live.ids(selected))) < 4
                or not (set(live.ids(selected)) - set(live.ids(head))) <= set(ids)
                or not (set(live.ids(selected)) & observer.protected_refs) <= set(ids)
                or (not frozen["active"] and ids != live.ids(selected))
            ):
                raise ValueError("Evidence guard failed")
            arms[arm] = dict(**score(result, frozen, sample["anchors"]), receipt=receipt)
            if receipt["status"] == "changed":
                arms[arm]["added_citation"] = live.citation(result[-1])
        labels = [f"{name}/{question['id']}@{t['path']}:{t['line']}" for t in question["targets"]]
        out[name + "/" + question["id"]] = dict(active=frozen["active"], labels=labels, arms=arms)
    return out


def summarize(cases):
    def hits(name):
        return {
            label
            for row in cases.values()
            if len(row["labels"]) > 1
            for label, pos in zip(row["labels"], row["arms"][name]["positions"], strict=True)
            if pos
        }

    audit = json.loads((ARCHIVE / "audit.json").read_bytes())
    before = hits("multipart")
    summary = {}
    multi = [v for v in cases.values() if len(v["labels"]) > 1]
    for mode in ("default", "multipart", "rules", "selective"):
        rows = [row["arms"][mode] for row in multi]
        found = hits(mode)
        arm = {
            "targets": sum(len(row["labels"]) for row in multi),
            "questions": len(multi),
            "active": sum(row["active"] for row in multi),
            "hits": len(found),
            "complete": sum(all(row["positions"]) for row in rows),
            "controls": len(cases) - len(multi),
            "control_hits": sum(
                all(row["arms"][mode]["positions"]) for row in cases.values() if len(row["labels"]) == 1
            ),
            "changed": sum(v["arms"][mode]["ids"] != v["arms"]["multipart"]["ids"] for v in cases.values()),
            "gained": sorted(found - before),
            "lost": sorted(before - found),
            "native_calls": sum(row.get("receipt", {}).get("rust", False) for row in rows),
            "vs_rules_order_changes": sum(v["arms"][mode]["ids"] != v["arms"]["rules"]["ids"] for v in cases.values()),
            "outcomes": dict(Counter(r["receipt"]["status"] for r in rows if "receipt" in r)),
        }
        if all(p["case"] in cases for p in audit["reviews"]["pairs"]):
            arm["preferred_citations"] = sum(
                p[p["decision"]]["ref_id"] in cases[p["case"]]["arms"][mode]["ids"]
                for p in audit["reviews"]["pairs"]
                if p["decision"] != "tie"
            )
            arm["recovered_lines"] = len(found.intersection(audit["gains_retained"]))
        summary[mode] = arm
    return summary


def main():
    from tree_sitter_language_pack import _native

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--set", choices=("reviewed", "fresh"), required=True)
    parser.add_argument("--repos", type=Path, help="Capture fresh pools first using the pinned local encoder")
    parser.add_argument("--artifact", type=Path)
    args = parser.parse_args()
    if args.repos:
        if args.set != "fresh" or args.artifact is None:
            parser.error("Use --repos with --set fresh --artifact FILE")
        for name, repo in zip(FRESH, ("uv", "freqtrade"), strict=True):
            asyncio.run(capture(name, args.repos / repo, args.directory, args.artifact))
    cases = {}
    args.output.mkdir(parents=True, exist_ok=True)
    fingerprints = {}
    for project in FRESH if args.set == "fresh" else PROJECTS:
        cases.update(run_project(project, args.directory))
        raw = ((args.directory if project in FRESH else ARCHIVE) / f"{project}.json").read_bytes()
        fingerprints[project] = live.digest(raw)
        if project in FRESH:
            (args.output / f"corpus-{project}.json").write_bytes(raw)
    summary = summarize(cases)
    output = dict(
        summary=summary,
        inputs=fingerprints,
        native_sha256=live.digest(Path(_native.__file__).read_bytes()),
        ranker_sha256=live.digest((live.ROOT / "graphrag_core/selective_rust.py").read_bytes()),
    )
    (args.output / f"{args.set}.json").write_text(json.dumps(output, indent=2, sort_keys=True) + "\n")
    with (args.output / f"{args.set}.jsonl").open("w") as stream:
        for key, value in sorted(cases.items()):
            print(json.dumps(dict(key=key, **value), sort_keys=True), file=stream)
    for key, row in summary.items():
        print(
            key,
            row["hits"],
            row["complete"],
            row["control_hits"],
            row["native_calls"],
            row["changed"],
            len(row["gained"]),
            len(row["lost"]),
        )


if __name__ == "__main__":
    main()
