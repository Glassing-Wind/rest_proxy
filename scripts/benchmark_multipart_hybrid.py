#!/usr/bin/env python3
"""Paired live hybrid benchmark over isolated snapshots, no persistent index or model changes."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from graphrag_core.code_evidence import HybridHead, candidate_limit, rerank_code  # noqa: E402
from local_embeddings.lmstudio import LMStudioConfig  # noqa: E402
from local_embeddings.strict_lmstudio import StrictLMStudioEncoder  # noqa: E402
from memory.embedded_runtime import EmbeddedRuntime  # noqa: E402
from scripts.benchmark_multipart_code import (  # noqa: E402
    FIXTURE,
    HOLDOUT,
    LIMIT,
    POOL,
    citation,
    digest,
    rank,
    snapshot,
    verified_anchor,
)

MODEL = "text-embedding-jina-embeddings-v2-base-code"
ARTIFACT_SHA = "ca9829b369c715e486e9fdf7ec9bee3f91ad91028d867220bb686732947b65a5"
DIM = 768
LANGUAGES = {"gin": "go", "petclinic": "java", "axum": "rust", "proxy": "python", "pydantic": "python"}
ORIGINAL = tuple(LANGUAGES)
LANGUAGES.update(axum_siblings="rust", pydantic_models="python")
PRESERVATION = tuple(LANGUAGES)
LANGUAGES.update(uv_client="rust", pydantic_graph="python")
RECOVERY_PROJECTS = tuple(LANGUAGES)
LANGUAGES.update(persistence="python", uv_filename="rust")
# Keep the previous archive's project manifest fixed.
BENCHMARK_LANGUAGES = dict(LANGUAGES, fresh="rust", fresh_python="python")
LEGACY_MODES = ("text", "vector", "baseline", "wide_head", "multipart", "anchored", "pool")
PRESERVATION_MODES = (*LEGACY_MODES, "wide_ranked")
MODES = (*PRESERVATION_MODES, "previous")


def include(name: str, path: str) -> bool:
    parts = Path(path).parts
    if name == "fresh":
        return path.startswith("crates/uv-resolver/src/") and path.endswith(".rs")
    if name == "fresh_python":
        return path.startswith(("freqtrade/plugins/", "freqtrade/resolvers/")) and path.endswith(".py")
    if name == "uv_filename":
        return path.startswith("crates/uv-distribution-filename/src/") and path.endswith(".rs")
    if name == "persistence":
        return path.startswith("freqtrade/persistence/") and path.endswith(".py")
    if name == "uv_client":
        return path.startswith("crates/uv-client/src/") and path.endswith(".rs")
    if name == "pydantic_graph":
        return path.startswith("pydantic_graph/pydantic_graph/") and path.endswith(".py")
    if name == "gin":
        return (
            path.endswith(".go")
            and not path.endswith("_test.go")
            and not ({"examples", "testdata"} & set(parts) or path == "test_helpers.go")
        )
    if name == "pydantic_models":
        return path.startswith("pydantic_ai_slim/pydantic_ai/models/") and path.endswith(".py")
    if name == "axum_siblings":
        return path.startswith(("axum-core/src/", "axum-extra/src/")) and path.endswith(".rs") and "tests" not in parts
    if name == "pydantic":
        return parts[:2] == ("pydantic_ai_slim", "pydantic_ai") and len(parts) == 3 and path.endswith(".py")
    if name == "petclinic":
        return path.startswith("src/main/java/") and path.endswith(".java")
    if name == "axum":
        return path.startswith("axum/src/") and path.endswith(".rs") and "tests" not in parts
    raise ValueError("Unknown snapshot")


def corpus(name: str, repo: Path, source: Path, revision: str) -> dict[str, str]:
    """Read committed blobs only, excluding symlinks and submodules."""
    if name == "proxy":
        return snapshot(source, revision)
    if len(revision) != 40 or not all(c in "0123456789abcdef" for c in revision):
        raise ValueError("Expected pinned Git object")

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo)

    hashes = {}
    for entry in git("ls-tree", "-rz", revision).split(b"\0"):
        if not entry:
            continue
        header, relative = entry.decode().split("\t", 1)
        mode, kind, obj = header.split()
        if kind != "blob" or mode not in {"100644", "100755"} or not include(name, relative):
            continue
        dest = source / relative
        if not dest.resolve().is_relative_to(source.resolve()):
            raise ValueError("Unsafe snapshot path")
        blob = git("cat-file", "blob", obj)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(blob)
        hashes[relative] = digest(blob)
    if not hashes:
        raise ValueError("Empty frozen corpus")
    return hashes


def anchor_line(name: str, source: Path, target: dict) -> str:
    if BENCHMARK_LANGUAGES[name] == "python":
        return verified_anchor(source, target)
    import tree_sitter_language_pack as ts

    path = (source / target["path"]).resolve(strict=True)
    if not path.is_relative_to(source.resolve()):
        raise ValueError("Anchor outside corpus")
    blob = path.read_bytes()
    tree = ts.get_parser(BENCHMARK_LANGUAGES[name]).parse(blob)
    line = target["line"] - 1
    lines = blob.split(b"\n")
    if line < 0 or line >= len(lines) or not lines[line].strip():
        raise ValueError("Invalid anchor line")
    point = (line, len(lines[line]) - len(lines[line].lstrip()))
    node = tree.root_node.descendant_for_point_range(point, point)
    while node is not None:
        if node.type in {"function_item", "method_declaration", "function_declaration", "constructor_declaration"}:
            symbol = node.child_by_field_name("name")
            if symbol is not None and symbol.text.decode() == target["symbol"]:
                return lines[line].decode().strip()
            break
        node = node.parent
    raise ValueError(f"Anchor is outside the declared function: {target}")


def fixtures(name: str):
    paths = [FIXTURE, HOLDOUT] if name == "proxy" else [ROOT / "benchmarks" / f"hybrid_{name}.json"]
    raw = {path.name: path.read_bytes() for path in paths}
    documents = [json.loads(data) for data in raw.values()]
    (revision,) = {doc["revision"] for doc in documents}
    cases = [case for doc in documents for case in doc["cases"]]
    if len({case["id"] for case in cases}) != len(cases):
        raise ValueError("Duplicate questions")
    return revision, {key: digest(data) for key, data in raw.items()}, cases


class ResponseAudit:
    """Observe actual embedding responses and ensure paired calls used identical query vectors."""

    def __init__(self):
        self.inputs = 0
        self.requests = 0
        self.query_hashes = None

    async def __call__(self, response):
        if response.request.url.path != "/v1/embeddings" or not response.is_success:
            return
        await response.aread()
        self.record(response.json())

    def record(self, payload: dict):
        if payload.get("model") != MODEL:
            raise ValueError("Wrong or missing model ID in the embedding response")
        vectors = [item["embedding"] for item in payload["data"]]
        if not vectors or any(len(vector) != DIM for vector in vectors):
            raise ValueError("Unexpected embedding dimension")
        self.inputs += len(vectors)
        self.requests += 1
        if self.query_hashes is not None:
            self.query_hashes.extend(digest(json.dumps(v).encode()) for v in vectors)


def ids(rows):
    return [row["ref_id"] for row in rows]


def anchored_replay(
    query: str, head: list[dict], pool: list[dict], *, protected=frozenset(), recover=False
) -> list[dict]:
    """Diagnostic only. Let the ranker start with the real short query's rows."""
    seen = set(ids(head))
    combined = head + [row for row in pool if row["ref_id"] not in seen]
    wide = {key: i for i, key in enumerate(ids(pool), 1)} if recover else None
    return rerank_code(combined[:POOL], query, LIMIT, protected_refs=protected, wide_ranks=wide)[:LIMIT]


def check_pair(arms: dict, query: str, query_hashes: list[str]) -> bool:
    if len(query_hashes) != 4 or len(set(query_hashes)) != 1:
        raise ValueError("Expected four matching live query embeddings")
    for mode, rows in arms.items():
        cap = POOL if mode == "pool" else LIMIT
        if not rows or len(rows) > cap or len(set(ids(rows))) != len(rows):
            raise ValueError(f"Invalid results for {mode}")
    active = candidate_limit(query, LIMIT) == POOL
    expected = arms["baseline"]
    if active:
        # Validate the observed short fusion against separately retrieved channels.
        observer = HybridHead(LIMIT)
        observer.observe(ids(arms["vector"]), ids(arms["text"]))
        expected = anchored_replay(query, expected, arms["pool"], protected=observer.protected_refs, recover=True)
    if ids(expected) != ids(arms["multipart"]):
        raise ValueError("Live rank disagrees with the paired candidate replay")
    return active


async def evaluate(runtime, audit, name, source, case, ordinal, timings, *, observe=None):
    # Send only the question and project to retrieval, never the expected source or line.
    query = case["query"]
    audit.query_hashes = []
    arms = {}
    for mode in ("baseline", "multipart") if ordinal % 2 == 0 else ("multipart", "baseline"):
        start = perf_counter_ns()
        arms[mode] = await runtime.search(name, query, "hybrid", LIMIT, multipart=mode == "multipart")
        timings.append({"id": case["id"], "mode": mode, "elapsed_ns": perf_counter_ns() - start})
    arms["pool"] = await runtime.search(name, query, "hybrid", POOL)
    arms["wide_head"] = arms["pool"][:LIMIT]
    arms["vector"] = await runtime.search(name, query, "vector", LIMIT)
    arms["text"] = await runtime.search(name, query, "text", LIMIT)
    active = check_pair(arms, query, audit.query_hashes)
    if observe is not None:
        await observe(runtime, audit, name, source, case, arms)
    audit.query_hashes = None
    # Reconstruct the prior flag without an extra embedding. Against the seven
    # original indexes the offline audit checks every previous citation and rank.
    head = HybridHead(LIMIT)
    head.observe(ids(arms["vector"]), ids(arms["text"]))
    arms["previous"] = (
        anchored_replay(query, arms["baseline"], arms["pool"], protected=head.protected_refs)
        if active
        else arms["baseline"]
    )
    arms["anchored"] = anchored_replay(query, arms["baseline"], arms["pool"]) if active else arms["baseline"]
    arms["wide_ranked"] = rerank_code(arms["pool"], query, LIMIT)[:LIMIT] if active else arms["baseline"]
    targets = []
    for target in case["targets"]:
        anchor = anchor_line(name, source, target)
        positions = {mode: rank(arms[mode], target, anchor) for mode in MODES}
        targets.append(dict(**target, anchor_sha256=digest(anchor.encode()), positions=positions))
    return {
        "id": case["id"],
        "active": active,
        "targets": targets,
        "pool_size": len(arms["pool"]),
        "pool_sha256": digest(json.dumps([citation(row) for row in arms["pool"]], sort_keys=True).encode()),
        "results": {arm: [citation(row) for row in arms[arm]] for arm in MODES if arm != "pool"},
    }


def summarize(cases, *, legacy=False):
    targets = [(c["id"], t) for c in cases for t in c["targets"]]
    summary = {
        "questions": len(cases),
        "active": sum(c["active"] for c in cases),
        "targets": len(targets),
    }
    recovery = bool(cases) and "previous" in cases[0]["results"]
    modes = MODES if recovery else (LEGACY_MODES if legacy else PRESERVATION_MODES)
    for mode in modes:
        hits = sum(bool(t["positions"][mode]) for _, t in targets)
        complete = sum(all(t["positions"][mode] for t in c["targets"]) for c in cases)
        summary[mode] = dict(hits=hits, complete=complete)
    # The fused top five may depend on retrieval depth. Measure that separately.
    pairs = (
        ("overall", "baseline", "multipart"),
        ("depth", "baseline", "wide_head"),
        ("ranking", "wide_head", "multipart" if legacy else "wide_ranked"),
        ("anchored_effect", "baseline", "anchored"),
    )
    if not legacy:
        pairs += (
            ("anchoring", "wide_ranked", "anchored"),
            ("protection", "anchored", "previous" if recovery else "multipart"),
        )
    if recovery:
        pairs += (("recovery", "previous", "multipart"),)
    for label, first, second in pairs:
        subset = [c for c in cases if label == "overall" or c["active"]]
        summary[label] = {
            "order_changed": [c["id"] for c in subset if c["results"][first] != c["results"][second]],
            "leader_changed": [c["id"] for c in subset if c["results"][first][0] != c["results"][second][0]],
        }
        for direction, yes, no in (("gained", second, first), ("lost", first, second)):
            summary[label][direction] = [
                {"id": c["id"], "path": t["path"], "line": t["line"]}
                for c in subset
                for t in c["targets"]
                if t["positions"][yes] and not t["positions"][no]
            ]
    return summary


async def benchmark(name: str, repo: Path, fingerprint: str, directory: Path, timings: list, *, observe=None) -> dict:
    revision, fixture_hashes, questions = fixtures(name)
    source = directory / "src"
    hashes = corpus(name, repo, source, revision)
    config = LMStudioConfig(
        base_url="http://127.0.0.1:1234",
        embed_model=MODEL,
        context_length=8192,
        eval_batch_size=512,
        embed_timeout_s=120,
        auto_load=False,
        max_batch_size=8,
        max_batch_tokens=8192,
        concurrency=2,
        input_token_margin=0.9,
        estimated_chars_per_token=3,
    )
    audit = ResponseAudit()
    encoder = StrictLMStudioEncoder(fingerprint, config)
    runtime = EmbeddedRuntime(str(directory / "state"), dimension=DIM)
    runtime._encoder = encoder
    try:
        encoder.provider._client_or_create().event_hooks["response"].append(audit)
        await encoder.connect()
        if encoder.dimension != DIM or audit.inputs != 1:
            raise RuntimeError("Incorrect embedding probe")
        print(name, "indexing", len(hashes), "files", flush=True)
        await runtime.index(str(source), name, sorted(hashes))
        publication = await runtime.overview(name)
        chunks = publication["retrieval"]["chunks"]
        if audit.inputs != chunks + 1:
            raise RuntimeError("Index embeddings do not match published chunk count")
        print(name, "searching", chunks, "chunks", flush=True)
        cases = [
            await evaluate(runtime, audit, name, source, case, i, timings, observe=observe)
            for i, case in enumerate(questions)
        ]
    finally:
        await runtime.close()

    return {
        "project": name,
        "revision": revision,
        "language": BENCHMARK_LANGUAGES[name],
        "fixture_sha256": fixture_hashes,
        "corpus_sha256": digest(json.dumps(hashes, sort_keys=True).encode()),
        "files": len(hashes),
        "chunks": chunks,
        "model": encoder.descriptor,
        "encoder_id": encoder.encoder_id,
        "embedding_requests": audit.requests,
        "verified_vectors": audit.inputs,
        "versions": {package: version(package) for package in ("tree-sitter-language-pack", "lancedb", "ladybug")},
        "limit": LIMIT,
        "pool_limit": POOL,
        "summary": {
            "multipart": summarize([c for c in cases if len(c["targets"]) > 1]),
            "controls": summarize([c for c in cases if len(c["targets"]) == 1]),
        },
        "cases": cases,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact", required=True, type=Path)
    parser.add_argument("--project", choices=BENCHMARK_LANGUAGES, required=True)
    parser.add_argument("--repo", type=Path, help="Local checkout of the named Git repository")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--timings", type=Path, help="Optional paired timing log, separate from deterministic results")
    args = parser.parse_args()
    timings = []
    if args.project != "proxy" and not args.repo:
        parser.error("--repo required for external repositories")
    with args.artifact.open("rb") as file:
        fingerprint = hashlib.file_digest(file, "sha256").hexdigest()
    if fingerprint != ARTIFACT_SHA:
        parser.error("Use the reviewed Jina v2 Base Code F16 model artifact")
    with TemporaryDirectory(prefix="multipart-hybrid-") as d:
        report = asyncio.run(benchmark(args.project, args.repo or ROOT, fingerprint, Path(d).resolve(), timings))
    if args.timings:
        args.timings.write_text(json.dumps(timings, indent=2) + "\n", encoding="utf-8")
    args.output.write_text(json.dumps(report, sort_keys=True, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"]["multipart"]["multipart"]))


if __name__ == "__main__":
    main()
