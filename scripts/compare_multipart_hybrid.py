#!/usr/bin/env python3
"""Compare frozen hybrid search reports offline. No model, repositories or indexes required."""

import argparse
import hashlib
import json
from pathlib import Path
import re

FIXTURES = Path(__file__).resolve().parents[1] / "benchmarks"
ORIGINAL = {"axum": "rust", "gin": "go", "petclinic": "java", "proxy": "python", "pydantic": "python"}
FRESH = {"axum_siblings": "rust", "pydantic_models": "python"}
MODES = {"baseline", "multipart", "text", "vector", "wide_head", "anchored", "pool"}


def _require(valid: bool, where: str, field: str) -> None:
    if not valid:
        raise ValueError(f"{where}: invalid or mismatched {field}")


def _check_case(case: dict, expected: dict, key: str, modes: set[str]) -> None:
    rows = case["results"]
    targets = case["targets"]
    _require(case["id"] == expected["id"] and type(case["active"]) is bool, key, "case")
    _require(len(targets) == len(expected["targets"]), key, "target count")
    _require(rows.keys() == modes - {"pool"}, key, "modes")
    _require(0 < case["pool_size"] <= 50 and bool(re.fullmatch("[a-f0-9]{64}", case["pool_sha256"])), key, "pool")
    for mode, citations in rows.items():
        _require(0 < len(citations) <= 5 and len({r["ref_id"] for r in citations}) == len(citations), key, mode)
    unchanged = len(targets) == 1 or not case["active"]
    if unchanged:
        _require(rows["baseline"] == rows["multipart"], key, "control or inactive order")
    for target, frozen in zip(targets, expected["targets"], strict=True):
        _require({k: target[k] for k in frozen} == frozen, key, "frozen target")
        _require(bool(re.fullmatch("[a-f0-9]{64}", target["anchor_sha256"])), key, "anchor")
        positions = target["positions"]
        _require(positions.keys() == modes, key, "positions")
        if unchanged:
            _require(positions["baseline"] == positions["multipart"], key, "control or inactive rank")
        for mode, pos in positions.items():
            if pos is None:
                continue
            cap = case["pool_size"] if mode == "pool" else len(rows[mode])
            _require(type(pos) is int and 1 <= pos <= cap, key, mode)
            if mode != "pool":
                row = rows[mode][pos - 1]
                _require(row["path"] == frozen["path"] and row["start"] <= frozen["line"] <= row["end"], key, mode)


def _load(directory: Path, name: str, language: str, reference: dict, modes: set[str]) -> tuple[dict, dict]:
    doc = json.loads((directory / f"{name}.json").read_bytes())
    files = ["multipart_code_cases.json", "multipart_code_holdout.json"] if name == "proxy" else [f"hybrid_{name}.json"]
    data = {file: (FIXTURES / file).read_bytes() for file in files}
    fingerprints = {file: hashlib.sha256(raw).hexdigest() for file, raw in data.items()}
    inputs = [json.loads(raw) for raw in data.values()]
    questions = [q for fixture in inputs for q in fixture["cases"]]
    _require(doc["project"] == name and doc["language"] == language, name, "project")
    _require(doc["fixture_sha256"] == fingerprints, name, "fixture hashes")
    _require({f["revision"] for f in inputs} == {doc["revision"]}, name, "revision")
    _require((doc["limit"], doc["pool_limit"]) == (5, 50), name, "limits")
    _require(doc["verified_vectors"] == 1 + doc["chunks"] + 4 * len(questions), name, "embedding count")
    for field in ("model", "encoder_id", "versions"):
        _require(doc[field] == reference[field], name, field)
    cases = {}
    for case, expected in zip(doc["cases"], questions, strict=True):
        key = f"{name}/{expected['id']}"
        _require(key not in cases, key, "duplicate question")
        _check_case(case, expected, key, modes)
        cases[key] = case
    return doc, cases


def _hits(cases: dict, mode: str) -> tuple[set[str], set[str]]:
    targets, complete = set(), set()
    for key, case in cases.items():
        found = [t for t in case["targets"] if t["positions"][mode]]
        targets.update(f"{key}@{t['path']}:{t['line']}" for t in found)
        if len(found) == len(case["targets"]):
            complete.add(key)
    return targets, complete


def _metrics(cases: dict, modes: set[str]) -> dict:
    result = {}
    for mode in sorted(modes):
        targets, questions = _hits(cases, mode)
        result[mode] = {"hits": len(targets), "complete": len(questions)}
    return result


def _delta(before: dict, mode: str, after: dict) -> dict:
    delta = {}
    for label, old, new in zip(("targets", "questions"), _hits(before, mode), _hits(after, "multipart"), strict=True):
        delta[f"{label}_gained"] = sorted(new - old)
        delta[f"{label}_lost"] = sorted(old - new)
    pairs = {k: (before[k]["results"][mode], c["results"]["multipart"]) for k, c in after.items()}
    delta["order_changed"] = sorted(k for k, (a, b) in pairs.items() if a != b)
    delta["leader_changed"] = sorted(k for k, (a, b) in pairs.items() if a[0] != b[0])
    return delta


def _group(cases: dict, modes: set[str], previous: dict | None = None) -> dict:
    result = {}
    for label, multipart in (("multipart", True), ("controls", False)):
        group = {k: c for k, c in cases.items() if (len(c["targets"]) > 1) == multipart}
        summary = {
            "questions": len(group),
            "targets": sum(len(c["targets"]) for c in group.values()),
            "active": sum(c["active"] for c in group.values()),
            "modes": _metrics(group, modes),
            "vs_baseline": _delta(group, "baseline", group),
        }
        if previous is not None:
            old = {key: previous[key] for key in group}
            summary["previous_modes"] = _metrics(old, MODES)
            summary["vs_previous"] = _delta(old, "multipart", group)
        result[label] = summary
    return result


def compare(old: Path, new: Path) -> dict:
    """Pair original cases by frozen identity. Keep fresh cases out of cross-run comparisons."""
    reference = json.loads((old / "axum.json").read_bytes())
    modes = MODES | {"wide_ranked"}
    previous, original, fresh = {}, {}, {}
    for name, language in (ORIGINAL | FRESH).items():
        doc, cases = _load(new, name, language, reference, modes)
        if name in FRESH:
            fresh.update(cases)
            continue
        prior, archived = _load(old, name, language, reference, MODES)
        for field in ("corpus_sha256", "files", "chunks"):
            _require(doc[field] == prior[field], name, field)
        for key, case in cases.items():
            anchors = [t["anchor_sha256"] for t in case["targets"]]
            _require(anchors == [t["anchor_sha256"] for t in archived[key]["targets"]], key, "anchors")
        original.update(cases)
        previous.update(archived)

    stability = {"questions": len(original)}
    for mode in ("baseline", "wide_head", "text", "vector"):
        stability[f"{mode}_changed"] = sorted(
            k for k, c in original.items() if c["results"][mode] != previous[k]["results"][mode]
        )
    stability["pool_sha256_changed"] = sorted(
        k for k, c in original.items() if c["pool_sha256"] != previous[k]["pool_sha256"]
    )
    return {
        "stability": stability,
        "original": _group(original, modes, previous),
        "fresh": _group(fresh, modes),
        "combined": _group(original | fresh, modes),
    }


def main() -> None:
    """Write only compact aggregate metrics and relative evidence identifiers."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--old", required=True, type=Path, help="Archived five-project directory")
    parser.add_argument("--new", required=True, type=Path, help="Seven-project directory")
    args = parser.parse_args()
    try:
        result = compare(args.old, args.new)
    except (OSError, KeyError, TypeError, IndexError, json.JSONDecodeError):
        parser.error("Missing or malformed report or fixture")
    except ValueError as error:
        parser.error(str(error))
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
