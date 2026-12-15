"""Compare installed fusion implementations offline using opaque IDs and frozen channel scores."""

import argparse
from collections import Counter
import hashlib
from importlib.metadata import version
import json
import math
from pathlib import Path

ARCHIVE = Path(__file__).resolve().parents[1] / "benchmarks/reports/2026-12-14/hybrid-context"
PROJECTS = (
    "axum",
    "axum_siblings",
    "gin",
    "petclinic",
    "proxy",
    "pydantic",
    "pydantic_graph",
    "pydantic_models",
    "uv_client",
    "persistence",
    "uv_filename",
)
LIMIT = 5


def fuse(lists):
    """Offer both libraries the same ranked vector and lexical hits. Never pass labels or source text."""
    from langchain_classic.retrievers.ensemble import EnsembleRetriever
    from langchain_core.documents import Document
    from langchain_core.runnables import RunnableLambda
    from llama_index.core import QueryBundle
    from llama_index.core.llms import MockLLM
    from llama_index.core.retrievers import BaseRetriever, QueryFusionRetriever
    from llama_index.core.retrievers.fusion_retriever import FUSION_MODES
    from llama_index.core.schema import NodeWithScore, TextNode

    class Fixed(BaseRetriever):
        def __init__(self, rows):
            super().__init__()
            self.rows = rows

        def _retrieve(self, query_bundle):
            return [NodeWithScore(node=TextNode(text=ref, id_=ref), score=score) for ref, score in self.rows]

    def channel(rows):
        return RunnableLambda(lambda _: [Document(page_content=ref) for ref, _ in rows])

    channels = [lists[mode] for mode in ("vector", "text")]
    ensemble = EnsembleRetriever(retrievers=[channel(rows) for rows in channels], weights=[0.5, 0.5], c=60)
    yield "langchain_rrf", [doc.page_content for doc in ensemble.invoke("replay")[:LIMIT]]
    for name, mode in (
        ("rrf", FUSION_MODES.RECIPROCAL_RANK),
        ("relative", FUSION_MODES.RELATIVE_SCORE),
        ("distribution", FUSION_MODES.DIST_BASED_SCORE),
    ):
        # One query disables expansion. No model calls, embeddings or prompts.
        ranker = QueryFusionRetriever(
            [Fixed(rows) for rows in channels],
            llm=MockLLM(),
            mode=mode,
            num_queries=1,
            similarity_top_k=LIMIT,
            use_async=False,
        )
        yield "llamaindex_" + name, [row.node_id for row in ranker.retrieve(QueryBundle("replay"))]


def check_case(case, reference):
    if case["id"] != reference["id"] or len(case["labels"]) != len(reference["targets"]):
        raise ValueError("Question or target drift")
    for depth, cap in (("short", LIMIT), ("wide", 50)):
        for channel in ("vector", "text"):
            hits = case["lists"][depth][channel]
            if (
                not 0 < len(hits) <= cap
                or len({k for k, _ in hits}) != len(hits)
                or any(not math.isfinite(value) for _, value in hits)
            ):
                raise ValueError("Invalid input channel")
    for mode in ("vector", "text"):
        original = [r["ref_id"] for r in reference["results"][mode]]
        if original != [k for k, _ in case["lists"]["short"][mode]]:
            raise ValueError("Short channel drift")
        for target, labels in zip(reference["targets"], case["labels"], strict=True):
            found = next((i for i, k in enumerate(original, 1) if k in labels), None)
            if found != target["positions"][mode]:
                raise ValueError("Target mismatch")


def compare(directory: Path, projects=PROJECTS):
    counters, details = {}, {}
    for project in projects:
        raw = (ARCHIVE / f"{project}.json").read_bytes()
        report = json.loads(raw)
        snapshot = json.loads((directory / f"{project}.json").read_bytes())
        if snapshot["project"] != project or hashlib.sha256(raw).hexdigest() != snapshot["archive_sha256"]:
            raise ValueError(f"Wrong archive for {project}")
        for case, ref in zip(snapshot["cases"], report["cases"], strict=True):
            check_case(case, ref)
            key = f"{project}/{ref['id']}"
            outcomes = {
                m: [bool(t["positions"][m]) for t in ref["targets"]]
                for m in ("baseline", "multipart", "vector", "text", "pool")
            }
            ranked = {}
            for depth in ("short", "wide"):
                lists = case["lists"][depth]
                union = {r for channel in lists.values() for r, _ in channel}
                outcomes[f"{depth}_available"] = [bool(union.intersection(group)) for group in case["labels"]]
                for name, refs in fuse(lists):
                    if len(set(refs)) != len(refs) or len(refs) != LIMIT or not set(refs) <= union:
                        raise ValueError(f"Invalid selection in {key}")
                    arm = f"{depth}_{name}"
                    outcomes[arm] = [bool(set(refs).intersection(group)) for group in case["labels"]]
                    ranked[arm] = refs
            section = "multipart" if ref["active"] else "controls"
            subset = project if project in ("uv_filename", "persistence") else "reviewed"
            for group in (section, f"{section}_{subset}"):
                for name, found in outcomes.items():
                    c = counters.setdefault(group, {}).setdefault(name, Counter())
                    c.update(questions=1, targets=len(found), complete=int(all(found)), hits=sum(found))
                    for prior in ("baseline", "multipart"):
                        pairs = list(zip(outcomes[prior], found, strict=True))
                        c.update(
                            {
                                f"lost_vs_{prior}": sum(a and not b for a, b in pairs),
                                f"gained_vs_{prior}": sum(b and not a for a, b in pairs),
                            }
                        )
            details[key] = {"top": ranked, "found": outcomes}
    return {
        "packages": {p: version(p) for p in ("llama-index-core", "langchain-classic", "langchain-core")},
        "scores": counters,
        "cases": details,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--project", choices=PROJECTS, action="append")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = compare(args.inputs, args.project or PROJECTS)
    args.output.write_text(json.dumps(report, sort_keys=True) + "\n")
    for name, result in report["scores"]["multipart"].items():
        print(name, result["hits"], result["complete"], result["gained_vs_multipart"], result["lost_vs_multipart"])
