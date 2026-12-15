#!/usr/bin/env python3
"""Audit five-citation recovery against both the native and previous hybrid searches offline."""

import argparse
from collections import Counter
import json
from pathlib import Path

if __package__:
    from . import compare_multipart_hybrid as paired
else:
    import compare_multipart_hybrid as paired

ORIGINAL = paired.ORIGINAL | paired.FRESH
FRESH = {"uv_client": "rust", "pydantic_graph": "python"}
ARCHIVED_MODES = paired.MODES | {"wide_ranked"}
MODES = ARCHIVED_MODES | {"previous"}


def _verify_replay(key: str, case: dict, old: dict) -> None:
    for field in ("active", "pool_size", "pool_sha256"):
        paired._require(case[field] == old[field], key, field)
    # The old opt-in must replay on the same ordered candidates and match at every rank.
    arms = {mode: mode for mode in ("baseline", "wide_head", "vector", "text")}
    arms["previous"] = "multipart"
    for current, prior in arms.items():
        paired._require(case["results"][current] == old["results"][prior], key, current)
    for target, frozen in zip(case["targets"], old["targets"], strict=True):
        paired._require(target["anchor_sha256"] == frozen["anchor_sha256"], key, "source line digest")
        for current, prior in (arms | {"pool": "pool"}).items():
            paired._require(target["positions"][current] == frozen["positions"][prior], key, current + " rank")


def _verify_budget(key: str, case: dict) -> None:
    rows = case["results"]
    paired._require(case["active"] == (len(case["targets"]) > 1), key, "eligibility")
    for mode in ("previous", "multipart"):
        paired._require(len(rows[mode]) == len(rows["baseline"]), key, "citation budget")
        paired._require(rows[mode][0] == rows["baseline"][0], key, "leader")
        if not case["active"]:
            paired._require(rows[mode] == rows["baseline"], key, "control order")
            for target in case["targets"]:
                ranks = target["positions"]
                paired._require(ranks[mode] == ranks["baseline"], key, "control rank")
    # A reference must retain its path, range and hash even when its position changes.
    seen = {}
    for arm in rows.values():
        for row in arm:
            paired._require(seen.setdefault(row["ref_id"], row) == row, key, "citation identity")


def _churn(cases: dict, mode: str) -> dict:
    retained = Counter()
    total = 0
    for case in cases.values():
        rows = case["results"]
        before = {row["ref_id"] for row in rows[mode]}
        after = {row["ref_id"] for row in rows["multipart"]}
        total += len(before)
        retained[str(len(before & after))] += 1
    kept = sum(int(size) * count for size, count in retained.items())
    return {
        "retained": kept,
        "removed": total - kept,
        "added": total - kept,
        "retained_slots_by_question": dict(retained),
    }


def _summarize(cases: dict) -> dict:
    groups = paired._group(cases, MODES)
    for label, summary in groups.items():
        group = {k: c for k, c in cases.items() if c["active"] == (label == "multipart")}
        summary["vs_previous"] = paired._delta(group, "previous", group)
        for mode in ("baseline", "previous"):
            summary[f"vs_{mode}"]["churn"] = _churn(group, mode)
    return groups


def _changes(cases: dict) -> list[dict]:
    """Make unlabelled substitutions visible even when the question score is unchanged."""
    changes = []
    for key, case in sorted(cases.items()):
        rows = case["results"]
        before, after = rows["previous"], rows["multipart"]
        if before == after:
            continue
        removed = [r for r in before if r not in after]
        added = [r for r in after if r not in before]
        paired._require(len(removed) == len(added) == 1, key, "additional swap budget")
        paired._require([r for r in before if r in after] == after[:-1], key, "retained order")
        paired._require(len([r for r in after if r not in rows["baseline"]]) <= 2, key, "total swap budget")
        changes.append(
            {
                "case": key,
                "removed": removed[0],
                "added": added[0],
                "newly_covered": [
                    t["line"] for t in case["targets"] if t["positions"]["multipart"] and not t["positions"]["previous"]
                ],
                "no_longer_covered": [
                    t["line"] for t in case["targets"] if t["positions"]["previous"] and not t["positions"]["multipart"]
                ],
            }
        )
    return changes


def _recovery(original: dict) -> dict:
    # Fix the denominator before consulting the new selector. Exclude one-part controls.
    cases = {k: c for k, c in original.items() if c["active"]}
    eligible = paired._hits(cases, "pool")[0] - paired._hits(cases, "previous")[0]
    found = paired._hits(cases, "multipart")[0]
    recovered, remaining = eligible & found, eligible - found
    return {
        "eligible_count": len(eligible),
        "recovered_count": len(recovered),
        "remaining_count": len(remaining),
        "recovered": sorted(recovered),
        "remaining": sorted(remaining),
    }


def audit(old: Path, new: Path) -> dict:
    """Validate the frozen inputs and compare exact line and complete-question coverage."""
    reference = json.loads((old / "axum.json").read_bytes())
    original, fresh = {}, {}
    for name, language in (ORIGINAL | FRESH).items():
        doc, cases = paired._load(new, name, language, reference, MODES)
        for key, case in cases.items():
            _verify_budget(key, case)
        if name in FRESH:
            fresh.update(cases)
            continue
        prior, archived = paired._load(old, name, language, reference, ARCHIVED_MODES)
        for field in ("corpus_sha256", "files", "chunks"):
            paired._require(doc[field] == prior[field], name, field)
        for key, case in cases.items():
            _verify_replay(key, case, archived[key])
        original.update(cases)
    return {
        "original": _summarize(original),
        "fresh": _summarize(fresh),
        "combined": _summarize(original | fresh),
        "recovery": _recovery(original),
        "changes": _changes(original | fresh),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--old", required=True, type=Path, help="Frozen seven-corpus hybrid-preservation reports")
    parser.add_argument("--new", required=True, type=Path, help="Nine-corpus candidate reports")
    args = parser.parse_args()
    try:
        result = audit(args.old, args.new)
    except (OSError, KeyError, TypeError, IndexError, json.JSONDecodeError):
        parser.error("Missing or malformed report or fixture")
    except ValueError as error:
        parser.error(str(error))
    print(json.dumps(result, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
