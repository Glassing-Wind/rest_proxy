"""Freeze rank inputs for offline fusion comparisons. Keep code, queries and embeddings local."""

import argparse
import asyncio
import hashlib
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from . import benchmark_multipart_hybrid as live
else:
    import benchmark_multipart_hybrid as live

ARCHIVE = live.ROOT / "benchmarks/reports/2026-12-14/hybrid-context"


async def collect(name: str, repo: Path, artifact: Path) -> dict:
    with artifact.open("rb") as stream:
        fingerprint = hashlib.file_digest(stream, "sha256").hexdigest()
    if fingerprint != live.ARTIFACT_SHA:
        raise ValueError("Model file mismatch")
    frozen = (ARCHIVE / f"{name}.json").read_bytes()
    cases = []

    async def capture(runtime, audit, project, source, case, arms):
        # Baseline has just checked four matching query vectors. Verify the deeper
        # vector search uses the very same input. The text search uses no model.
        query = case["query"]
        wide = {mode: await runtime.search(project, query, mode, live.POOL) for mode in ("vector", "text")}
        if len(audit.query_hashes) != 5 or len(set(audit.query_hashes)) != 1:
            raise ValueError("Deep vector drift")
        rows, lists = {}, {}
        for depth, channels in (("short", arms), ("wide", wide)):
            lists[depth] = {}
            for mode, field in (("vector", "_distance"), ("text", "_score")):
                hits = channels[mode]
                cap = live.LIMIT if depth == "short" else live.POOL
                if not 0 < len(hits) <= cap or len(set(live.ids(hits))) != len(hits):
                    raise ValueError("Invalid channel")
                scores = {}
                for row in hits:
                    ident = row["ref_id"]
                    if live.citation(rows.setdefault(ident, row)) != live.citation(row):
                        raise ValueError("Citation drift")
                    score = float(row[field])
                    if not math.isfinite(score):
                        raise ValueError("Nonfinite score")
                    scores[ident] = -score if mode == "vector" else score
                lists[depth][mode] = list(scores.items())
        # Record relevance separately, never pass it to a ranking function.
        labels = []
        for target in case["targets"]:
            anchor = live.anchor_line(project, source, target)
            labels.append(sorted(k for k, row in rows.items() if live.rank([row], target, anchor)))
        cases.append({"id": case["id"], "lists": lists, "labels": labels})

    with TemporaryDirectory(prefix="hybrid-fusion-") as tmp:
        result = await live.benchmark(name, repo, fingerprint, Path(tmp), [], observe=capture)
    previous = json.loads(frozen)
    for key in ("verified_vectors", "embedding_requests"):
        if result.pop(key) != previous.pop(key) + len(cases):
            raise ValueError(f"Unexpected {key}")
    if result != previous:
        raise ValueError("Reference results changed")
    return {"project": name, "archive_sha256": live.digest(frozen), "cases": cases}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", choices=live.LANGUAGES, required=True)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--artifact", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    data = asyncio.run(collect(args.project, args.repo, args.artifact))
    args.output.write_text(json.dumps(data, sort_keys=True, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
