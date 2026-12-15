"""Evaluate the installed duplicate-aware Rust reranker on frozen embedded hybrid candidates."""

import argparse
from collections import Counter
import hashlib
from importlib import metadata
import json
import math
import os
from pathlib import Path
from time import perf_counter_ns

if __package__:
    from .capture_hybrid_fusion import ARCHIVE, live
    from .compare_hybrid_fusion import PROJECTS
else:
    from capture_hybrid_fusion import ARCHIVE, live
    from compare_hybrid_fusion import PROJECTS

import tree_sitter_language_pack as pack
from tree_sitter_language_pack import _native
from memory import retrieval_duplicates as duplicate
from memory import retrieval_policy as policy
from memory import retrieval_telemetry as telemetry

PROFILES = live.ROOT / "benchmarks/rust_rerank_profiles.json"
FUSION = live.ROOT / "benchmarks/reports/2026-12-15/fusion.json"


def flags(profile, query):
    """Use Rest Proxy's real environment parser in this process only."""
    from unittest.mock import patch

    clean = {k: v for k, v in os.environ.items() if not k.startswith("LM_PROXY_DUPLICATE_")}
    clean["LM_PROXY_DUPLICATE_ROLLOUT_STAGE"] = profile["stage"]
    clean.update({"LM_PROXY_DUPLICATE_" + k.upper(): str(v) for k, v in profile.items() if k != "stage"})
    intent = policy.implementation_query_class(query) if policy.implementation_query_intent(query) else None
    with patch.dict(os.environ, clean, clear=True):
        result = telemetry.duplicate_experiment_flags_with_query_class("code", intent)
    enabled = (profile["stage"] != "exact_only", profile["stage"] != "exact_only", profile["stage"] == "stage3")
    if (
        tuple(result[k + "_suppression"] for k in ("boilerplate_variant", "canonical_docs_mirror", "helper_clone"))
        != enabled
    ):
        raise ValueError("Wrong stage")
    if any(result.get(k) != v for k, v in profile.items() if k != "stage"):
        raise ValueError("Experiment override ignored")
    return result


def prepare(rows, query):
    mapped = [dict(row, relevance_score=row["_relevance_score"]) for row in rows]
    if not all(math.isfinite(row["relevance_score"]) and row["relevance_score"] > 0 for row in mapped):
        raise ValueError("Missing hybrid relevance")
    prepared = duplicate._prepare_results_for_duplicate_rerank(mapped, query=query, mode="code")
    return mapped, (
        [row["content"] for row in prepared],
        [duplicate.candidate_relevance_score(row) for row in prepared],
        query,
        "code",
        duplicate._context_payload(prepared),
    )


def validate(trace, scores, config):
    if trace["experiments"] != {"query_class_override": None, **config}:
        raise ValueError("Rust did not echo the requested policy")
    candidates = trace["candidates"]
    if sorted(c["idx"] for c in candidates) != list(range(len(scores))) or not all(
        math.isclose(c["base_relevance"], scores[c["idx"]], abs_tol=1e-10) for c in candidates
    ):
        raise ValueError("Missing native trace or wrong scores")
    selection = trace["selection"]
    kept, suppressed = selection["keep_indices"], selection["suppressed_indices"]
    if sorted(kept + suppressed) != list(range(len(scores))):
        raise ValueError("Duplicate, missing or reintroduced candidate")
    if len(kept) < live.LIMIT:
        raise ValueError("Too few survivors")
    return kept


def verify(sample, case, frozen):
    if sample["id"] != case["id"] or case["id"] != frozen["id"]:
        raise ValueError("Question drift")
    pool = sample["rows"]
    citations = [live.citation(r) for r in pool]
    if live.digest(json.dumps(citations, sort_keys=True).encode()) != frozen["pool_sha256"]:
        raise ValueError("Pool drift")
    if len(set(live.ids(pool))) != len(pool) or len(pool) != frozen["pool_size"]:
        raise ValueError("Invalid pool size")
    if not all(live.digest(r["content"].encode()) == c["sha256"] for r, c in zip(pool, citations, strict=True)):
        raise ValueError("Content drift")
    for target, line in zip(frozen["targets"], sample["anchors"], strict=True):
        if (
            live.digest(line.encode()) != target["anchor_sha256"]
            or live.rank(pool, target, line) != target["positions"]["pool"]
        ):
            raise ValueError("Changed source evidence")
    return pool


def score(rows, frozen, anchors):
    if len(rows) != live.LIMIT or len(set(live.ids(rows))) != live.LIMIT:
        raise ValueError("Citation budget violation")
    return {
        "ids": live.ids(rows),
        "positions": [live.rank(rows, t, line) for t, line in zip(frozen["targets"], anchors, strict=True)],
    }


def evaluate(project, directory, profiles, *, raw_scores=False):
    samples = (directory / f"{project}.jsonl").read_text().splitlines()
    reference = json.loads((ARCHIVE / f"{project}.json").read_bytes())
    revision, fingerprints, questions = live.fixtures(project)
    if (revision, fingerprints) != (reference["revision"], reference["fixture_sha256"]):
        raise ValueError("Fixture drift")
    out, timings = {}, []
    for number, (raw, case, frozen) in enumerate(zip(samples, questions, reference["cases"], strict=True)):
        sample = json.loads(raw)
        rows = verify(sample, case, frozen)
        query = case["query"]
        start = perf_counter_ns()
        mapped, prepared = prepare(rows, query)
        prepare_ns = perf_counter_ns() - start
        ranks = {k: n for n, k in enumerate(live.ids(rows), 1)}
        head = live.HybridHead(live.LIMIT)
        head.observe(live.ids(frozen["results"]["vector"]), live.ids(frozen["results"]["text"]))
        arms, traces = {}, {}
        key = project + "/" + case["id"]
        for name in ("baseline", "wide_head", "multipart"):
            arms[name] = {
                "ids": live.ids(frozen["results"][name]),
                "positions": [t["positions"][name] for t in frozen["targets"]],
            }

        def with_selector(survivors):
            return live.rerank_code(survivors, query, live.LIMIT, protected_refs=head.protected_refs, wide_ranks=ranks)[
                : live.LIMIT
            ]

        arms["wide_multipart"] = score(with_selector(rows), frozen, sample["anchors"])
        # Exploratory ablation. Keep metadata and query constant, change only
        # the scores presented to the native binding. Also isolate score sorting.
        if raw_scores:
            sorted_rows = [rows[i] for i in sorted(range(len(rows)), key=lambda i: -prepared[1][i])]
            arms["prepared_sort"] = score(sorted_rows[: live.LIMIT], frozen, sample["anchors"])
            arms["prepared_sort_multipart"] = score(with_selector(sorted_rows), frozen, sample["anchors"])
            original_scores = [row["_relevance_score"] for row in rows]
            changed = sum(a != b for a, b in zip(original_scores, prepared[1], strict=True))
            prepared = (prepared[0], original_scores, *prepared[2:])
        # Match the full contract once per policy and corpus. Bypass its silent
        # fallback for all measurements and reuse identical prepared inputs.
        order = list(profiles)
        offset = number % len(order)
        for name in order[offset:] + order[:offset]:
            config = flags(profiles[name], query)
            tick = perf_counter_ns()
            trace = pack.trace_diverse_texts(*prepared, json.dumps(config))
            native_ns = perf_counter_ns() - tick
            keep = validate(trace, prepared[1], config)
            if number == 0 and not raw_scores:
                contract = duplicate.rerank_retrieval_results_contract(
                    mapped, query=query, experiments=config, include_debug=True
                )
                if contract["keep_indices"] != keep or contract["candidates"] != trace["candidates"]:
                    raise ValueError("Native result differs from Rest Proxy contract")
            if raw_scores:
                name = "raw_" + name
            if name == "stage2":
                # Diagnostic only. Hold the survivors fixed and undo the diversity ordering.
                original = [rows[i] for i in sorted(keep)]
                arms["filter_only"] = score(original[: live.LIMIT], frozen, sample["anchors"])
                arms["filter_only_multipart"] = score(with_selector(original), frozen, sample["anchors"])
            selected = [rows[i] for i in keep]
            tick = perf_counter_ns()
            both = with_selector(selected)
            selector_ns = perf_counter_ns() - tick
            if not set(live.ids(both)) <= set(live.ids(selected)):
                raise ValueError("Suppressed evidence reappeared")
            arms[name] = score(selected[: live.LIMIT], frozen, sample["anchors"])
            arms[name + "_multipart"] = score(both, frozen, sample["anchors"])
            if not frozen["active"] and arms[name] != arms[name + "_multipart"]:
                raise ValueError("Single-part bypass changed order")
            sel = trace["selection"]
            traces[name] = {
                "kept_sha256": live.digest(json.dumps(keep).encode()),
                "exact": sel["exact_suppressed_indices"],
                "suppressed": sel["suppressed_indices"],
                "experimental": trace["telemetry"]["experimental_suppressions"],
            }
            timings.append([key, name, prepare_ns, native_ns, selector_ns])
        out[key] = {"active": frozen["active"], "pool": len(rows), "arms": arms, "traces": traces}
        if raw_scores:
            out[key]["changed_scores"] = changed
    return out, timings


def comparisons(cases):
    """Compare identities, not just counts. Keep graded context separate from hits."""
    library = json.loads(FUSION.read_bytes())
    audit = json.loads((ARCHIVE / "audit.json").read_bytes())
    questions = {
        project + "/" + case["id"]: case
        for project in PROJECTS
        for case in json.loads((ARCHIVE / f"{project}.json").read_bytes())["cases"]
    }
    if questions.keys() != cases.keys() or questions.keys() != library["cases"].keys():
        raise ValueError("Comparator questions differ")
    methods = set(next(iter(cases.values()))["arms"])
    library_methods = set(next(iter(library["cases"].values()))["top"])
    preferred = [(p["case"], p[p["decision"]]["ref_id"]) for p in audit["reviews"]["pairs"] if p["decision"] != "tie"]
    original = [
        (p["case"], p["removed"]["ref_id"])
        for p in audit["transfer"]["swaps_before"]
        if p["case"].split("/")[1] in {"filename-05", "filename-08", "filename-10"}
    ]
    if (len(preferred), len(original)) != (34, 3):
        raise ValueError("Context sample changed")
    hits, controls, complete, ids = {}, {}, {}, {}
    for name in sorted(methods | library_methods):
        hits[name], controls[name], complete[name], ids[name] = set(), set(), set(), {}
        for key, case in cases.items():
            reference = library["cases"][key]
            targets = questions[key]["targets"]
            if name in methods:
                arm = case["arms"][name]
                found = [bool(i) for i in arm["positions"]]
                selected = arm["ids"]
                if name in ("baseline", "multipart") and found != reference["found"][name]:
                    raise ValueError("Different native baseline")
            else:
                found = reference["found"][name]
                selected = reference["top"][name]
            if len(selected) != live.LIMIT or len(set(selected)) != live.LIMIT or len(found) != len(targets):
                raise ValueError("Comparator budget or target drift")
            ids[name][key] = selected
            if case["active"]:
                if all(found):
                    complete[name].add(key)
                for target, ok in zip(targets, found, strict=True):
                    if ok:
                        hits[name].add(f"{key}@{target['path']}:{target['line']}")
            elif all(found):
                controls[name].add(key)
    scores = {}
    for name, lines in hits.items():
        scores[name] = {
            "lines": len(lines),
            "complete": len(complete[name]),
            "controls": len(controls[name]),
            "preferred_ids": sum(ref in ids[name][key] for key, ref in preferred),
            "transfer_original_ids": sum(ref in ids[name][key] for key, ref in original),
            "recovered_lines": len(lines.intersection(audit["gains_retained"])),
            "vs_multipart": {
                "new_lines": sorted(lines - hits["multipart"]),
                "lost_lines": sorted(hits["multipart"] - lines),
                "new_controls": sorted(controls[name] - controls["multipart"]),
                "lost_controls": sorted(controls["multipart"] - controls[name]),
                "same_order": sum(out == ids["multipart"][key] for key, out in ids[name].items()),
                "same_leader": sum(out[0] == ids["multipart"][key][0] for key, out in ids[name].items()),
            },
        }
    return scores


def combine(cases, raw):
    """Require identical controls before combining the two score paths."""
    if cases.keys() != raw.keys():
        raise ValueError("Missing raw-score replay")
    for key, case in cases.items():
        other = raw[key]
        if (case["pool"], case["active"]) != (other["pool"], other["active"]):
            raise ValueError("Different raw-score pool")
        for field in ("arms", "traces"):
            if any(case[field][name] != other[field][name] for name in case[field].keys() & other[field].keys()):
                raise ValueError("Control drift")
            case[field].update(other[field])
        case["changed_scores"] = other["changed_scores"]


def report(cases, timings, directory):
    import csv
    from statistics import median
    import platform

    profiles = json.loads(PROFILES.read_bytes())
    profiles.update({"raw_" + k: v for k, v in profiles.items()})
    expected = Counter((key, name) for key in cases for name in profiles)
    if Counter((row[0], row[1]) for row in timings) != expected:
        raise ValueError("Incomplete measurement")
    scores = comparisons(cases)
    policies = {}
    for name in profiles:
        traces = [c["traces"][name] for c in cases.values()]
        costs = [row for row in timings if row[1] == name]
        base = "raw_stage2" if name.startswith("raw_") else "stage2"
        policies[name] = {
            "compare_to": base,
            "configuration": flags(profiles[name], "format order totals"),
            "suppressed": sum(len(t["suppressed"]) for t in traces),
            "exact": sum(len(t["exact"]) for t in traces),
            "experimental": sum(t["experimental"] for t in traces),
            "different_trace_vs_stage2": sum(c["traces"][name] != c["traces"][base] for c in cases.values()),
            "different_top_five_vs_stage2": {
                name + s: sum(c["arms"][name + s] != c["arms"][base + s] for c in cases.values())
                for s in ("", "_multipart")
            },
            "median_ms": {
                "prepare": round(median(x[2] for x in costs) / 1e6, 3),
                "native_trace": round(median(x[3] for x in costs) / 1e6, 3),
                "selector_active": round(median(x[4] for x in costs if cases[x[0]]["active"]) / 1e6, 3),
            },
        }
    frozen = json.loads((ARCHIVE / f"{PROJECTS[0]}.json").read_bytes())
    summary = {
        "limit": live.LIMIT,
        "pool_limit": live.POOL,
        "questions": len(cases),
        "multipart": sum(c["active"] for c in cases.values()),
        "projects": list(PROJECTS),
        "candidates": sum(c["pool"] for c in cases.values()),
        "scores_changed_by_preparation": sum(c["changed_scores"] for c in cases.values()),
        "questions_with_changed_scores": sum(c["changed_scores"] > 0 for c in cases.values()),
        "native_version": metadata.version("tree-sitter-language-pack"),
        "native_sha256": hashlib.sha256(Path(_native.__file__).read_bytes()).hexdigest(),
        "platform": [platform.system(), platform.machine(), platform.python_version()],
        "model": frozen["model"],
        "encoder_id": frozen["encoder_id"],
        "comparators": json.loads(FUSION.read_bytes())["packages"],
        "inputs": {
            path.name: live.digest(path.read_bytes())
            for path in (PROFILES, FUSION, ARCHIVE / "audit.json", *(ARCHIVE / f"{p}.json" for p in PROJECTS))
        },
        "profiles": policies,
        "scores": scores,
    }
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    with (directory / "cases.jsonl").open("w") as out:
        for key, case in sorted(cases.items()):
            # Deduplicate exact matches, including position and profile fingerprints.
            def compact(values):
                unique = {}
                for arm, value in sorted(values.items()):
                    unique.setdefault(json.dumps(value, sort_keys=True), []).append(arm)
                return [{"methods": names, **json.loads(v)} for v, names in unique.items()]

            print(
                json.dumps(
                    {**case, "case": key, "arms": compact(case["arms"]), "traces": compact(case["traces"])},
                    sort_keys=True,
                ),
                file=out,
            )
    with (directory / "timings.csv").open("w", newline="") as out:
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(("case", "profile", "shared_prepare_ns", "native_trace_ns", "selector_ns"))
        writer.writerows(timings)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    profiles = json.loads(PROFILES.read_bytes())
    cases, timings = {}, []
    for project in PROJECTS:
        rows, costs = evaluate(project, args.directory, profiles)
        cases.update(rows)
        timings.extend(costs)
    raw = {}
    for project in PROJECTS:
        rows, costs = evaluate(project, args.directory, profiles, raw_scores=True)
        raw.update(rows)
        timings.extend(costs)
    combine(cases, raw)
    report(cases, timings, args.output)


if __name__ == "__main__":
    main()
