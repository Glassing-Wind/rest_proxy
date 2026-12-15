#!/usr/bin/env python3
"""Compare a context veto with frozen recovery results and blind pair judgments offline."""

import argparse
from collections import Counter
from copy import deepcopy
import hashlib
import json
from pathlib import Path

if __package__:
    from . import audit_multipart_recovery as recovery
    from . import compare_multipart_hybrid as paired
else:
    import audit_multipart_recovery as recovery
    import compare_multipart_hybrid as paired


def _outcome(key: str, before: dict, after: dict) -> str:
    """Require either the exact old result or a complete veto, including target ranks."""
    recovery._verify_budget(key, before)
    recovery._verify_budget(key, after)
    if before == after:
        return "replace" if before["results"]["previous"] != before["results"]["multipart"] else "unchanged"
    veto = deepcopy(before)
    veto["results"]["multipart"] = before["results"]["previous"]
    for target in veto["targets"]:
        target["positions"]["multipart"] = target["positions"]["previous"]
    paired._require(veto == after, key, "unexpected change to evidence, positions or inputs")
    return "keep"


def _reviews(raw: bytes, changes: list[dict], outcomes: dict[str, str]) -> dict:
    entries = json.loads(raw)
    neutral = [c for c in changes if not c["newly_covered"] and not c["no_longer_covered"]]
    counts, agreement, differences = Counter(), Counter(), []
    records = []
    for entry, change in zip(entries["cases"], neutral, strict=True):
        key = change["case"]
        paired._require(entry["case"] == key and len(entry["reviews"]) == 2, key, "review pair")
        opinions = [r["prefer"] for r in entry["reviews"]]
        decision = entry["decision"]
        paired._require(set(opinions + [decision]) <= {"keep", "replace", "tie"}, key, "verdict")
        paired._require(all(r["reason"].strip() for r in entry["reviews"]), key, "review reasons")
        if opinions[0] == opinions[1]:
            paired._require(decision == opinions[0], key, "agreed decision")
            agreement[decision] += 1
        else:
            paired._require(bool(entry.get("adjudication", "").strip()), key, "adjudication")
        result = outcomes[key]
        counts[f"{decision}_{result}"] += 1
        if decision != "tie" and decision != result:
            differences.append(key)
        records.append(
            {
                "case": key,
                "decision": decision,
                "outcome": result,
                "keep": change["removed"],
                "replace": change["added"],
            }
        )
    return {
        "sha256": hashlib.sha256(raw).hexdigest(),
        "reviewed_commit": entries["reviewed_commit"],
        "agreement": dict(agreement),
        "counts": dict(counts),
        "disagreements_with_decision": differences,
        "pairs": records,
    }


def _compare(old: Path, new: Path, projects: dict[str, str], reference: dict) -> tuple[dict, dict]:
    before, after, outcomes = {}, {}, {}
    for name, language in projects.items():
        prior, archived = paired._load(old, name, language, reference, recovery.MODES)
        doc, current = paired._load(new, name, language, reference, recovery.MODES)
        for field in ("corpus_sha256", "files", "chunks"):
            paired._require(doc[field] == prior[field], name, field)
        for key, case in current.items():
            outcomes[key] = _outcome(key, archived[key], case)
        before.update(archived)
        after.update(current)
    changed = recovery._changes(before)
    result = {}
    for label, active in (("multipart", True), ("controls", False)):
        base = {key: case for key, case in before.items() if case["active"] == active}
        revised = {key: after[key] for key in base}
        result[label] = {
            "questions": len(base),
            "targets": sum(len(c["targets"]) for c in base.values()),
            "scores": paired._metrics(revised, {"baseline", "previous", "multipart", "pool"}),
            "before": paired._metrics(base, {"multipart"})["multipart"],
            "vs_before": paired._delta(base, "multipart", revised),
            "vs_default": paired._delta(base, "baseline", revised),
            "slots_vs_previous": recovery._churn(revised, "previous"),
        }
    result["changes"] = {change["case"]: outcomes[change["case"]] for change in changed}
    return result, {"before": before, "after": after, "swaps": changed, "outcomes": outcomes}


def audit(old: Path, new: Path) -> dict:
    """Keep previously reviewed cases separate from independent evaluation."""
    reference = json.loads((old / "axum.json").read_bytes())
    reviewed, data = _compare(old, new, recovery.ORIGINAL | recovery.FRESH, reference)
    reviews = _reviews((new / "reviews.json").read_bytes(), data["swaps"], data["outcomes"])
    gains = paired._hits(data["before"], "multipart")[0] - paired._hits(data["before"], "previous")[0]
    current = paired._hits(data["after"], "multipart")[0]
    original = {k: c for k, c in data["after"].items() if k.split("/")[0] in recovery.ORIGINAL}
    holdout, fresh = _compare(new / "before", new, {"persistence": "python"}, reference)
    holdout["swaps_before"] = fresh["swaps"]
    initial, _ = _compare(new / "before", new / "first-pass", {"persistence": "python"}, reference)
    transfer, unseen = _compare(new / "before", new, {"uv_filename": "rust"}, reference)
    transfer["swaps_before"] = unseen["swaps"]
    return {
        "reviews": reviews,
        "reviewed_sets": reviewed,
        "original_recovery": recovery._recovery(original),
        "gains_retained": sorted(gains & current),
        "gains_lost": sorted(gains - current),
        "holdout_first_pass": initial,
        "holdout": holdout,
        "transfer": transfer,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--old", required=True, type=Path, help="Frozen hybrid-recovery directory")
    parser.add_argument("--new", required=True, type=Path, help="Context results, reviews and holdout comparator")
    args = parser.parse_args()
    try:
        result = audit(args.old, args.new)
    except (OSError, KeyError, TypeError, IndexError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
