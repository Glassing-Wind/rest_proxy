"""Experimental, opt-in evidence completion on an already authorized candidate pool.

Only the adapters see domain-specific evidence. Rust gets a single clause,
scores and local snippets. It never gets to rerank the answer itself.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
import json
import math

from graphrag_core.multipart import split_question


@dataclass(frozen=True)
class Candidate:
    text: str
    path: str
    relevance: float


@dataclass(frozen=True)
class Support:
    score: float
    cues: frozenset[str]
    eligible: bool


def _native_order(clause, keys, candidates, mode):
    import tree_sitter_language_pack as pack

    items = [candidates[key] for key in keys]
    scores = [item.relevance for item in items]
    if not all(math.isfinite(v) for v in scores):
        raise ValueError("Nonfinite relevance")
    context = [{"file_path": item.path, "metadata": {}} for item in items]
    # Disable experimental clone suppression. A tiny change in a number
    # can change the answer in either domain.
    policy = dict(
        boilerplate_variant_suppression=False, canonical_docs_mirror_suppression=False, helper_clone_suppression=False
    )
    trace = pack.trace_diverse_texts(
        [row.text for row in items], scores, clause, mode, json.dumps(context), json.dumps(policy)
    )
    selection = trace["selection"]
    keep = selection["keep_indices"]
    suppressed = selection["suppressed_indices"]
    if (
        sorted(keep + suppressed) != list(range(len(keys)))
        or not keep
        or sorted(suppressed) != sorted(selection["exact_suppressed_indices"])
        or any(trace["experiments"][k] != v for k, v in policy.items())
        or sorted(r["idx"] for r in trace["candidates"]) != list(range(len(keys)))
        or any(not math.isclose(r["base_relevance"], scores[r["idx"]], abs_tol=1e-10) for r in trace["candidates"])
    ):
        raise ValueError("Native trace did not match the supplied candidates")
    return [keys[i] for i in keep]


def propose(
    query: str,
    visible: Sequence[str],
    candidates: Mapping[str, Candidate],
    clauses: Sequence[Mapping[str, Support]],
    protected: set[str],
    *,
    mode: str,
    veto: Callable[[str, str], bool],
    native: bool = True,
) -> tuple[list[str], dict]:
    """One proposal at most. A protected answer or a failed check is final."""
    current = list(visible)
    parts = split_question(query)
    if len(current) != 5 or not 2 <= len(parts) <= 4:
        return current, {"status": "bypass"}
    if len(set(current)) != 5 or len(clauses) != len(parts) or mode not in {"code", "docs"}:
        raise ValueError("Invalid shortlist or clauses")
    pinned = protected.union(current[:2])
    weakness = dict.fromkeys(current, 0.0)
    opportunities = []
    for index, evidence in enumerate(clauses):
        present = [k for k in current if k in evidence]
        best = max(present, key=lambda k: evidence[k].score, default=None)
        prior = evidence[best].score if best else 0
        if prior:
            pinned.add(best)
        covered = set().union(*(evidence[k].cues for k in present))
        for k in present:
            weakness[k] = max(weakness[k], evidence[k].score / max(prior, 1))
            if evidence[k].cues - set().union(*(evidence[o].cues for o in present if o != k)):
                pinned.add(k)
        # Only admit independently eligible challengers with new clause evidence.
        # Retain a bounded competitive band rather than reranking the full pool.
        eligible = [
            k
            for k, hit in evidence.items()
            if k not in current and hit.eligible and hit.cues - covered and hit.score >= max(5, 0.75 * prior)
        ]
        if eligible:
            eligible.sort(key=lambda k: (-evidence[k].score, -candidates[k].relevance, k))
            top = evidence[eligible[0]].score
            shortlist = [k for k in eligible if evidence[k].score >= 0.75 * top][:12]
            opportunities.append((top / max(prior, 5), index, shortlist))
    if not opportunities:
        return current, {"status": "no_gap"}
    # A replacement must be weak across ALL clauses. Scores from different
    # clauses are compared relative to each clause's own best visible hit.
    drops = [k for k in reversed(current) if k not in pinned and weakness[k] <= 0.60]
    if not drops:
        return current, {"status": "protected"}
    drop = min(drops, key=weakness.get)
    _, index, keys = max(opportunities, key=lambda entry: entry[0])
    # Use the visible rows as diversity context. Their order and membership
    # are controlled by this guard, never by native suppression.
    pool = current + keys
    proposal = keys[0]
    if native:
        ranked = _native_order(parts[index], pool, candidates, mode)
        proposal = next((k for k in ranked if k in keys), None)
    receipt = {"clause": index + 1, "challengers": len(keys), "rust": native}
    if proposal is None or veto(drop, proposal):
        return current, dict(receipt, status="veto")
    return [k for k in current if k != drop] + [proposal], dict(receipt, status="changed", removed=drop, added=proposal)


def fill_code(query, selected, head, pool, protected_refs=(), *, native=True):
    """Explicit post-pass for a multipart code result, after access and run filtering."""
    from collections import Counter
    from graphrag_core import code_evidence as code

    clauses = code._clauses(query)
    if not clauses or len(selected) != 5 or len(pool) > 50:
        return selected, {"status": "bypass"}
    rows = {r["ref_id"]: r for r in pool}
    ids = [r["ref_id"] for r in selected]
    if (
        len(rows) != len(pool)
        or len(set(ids)) != 5
        or len({(r["project_id"], r["run_id"]) for r in [*selected, *head, *pool]}) != 1
        or any(k not in rows or rows[k]["content"] != r["content"] for k, r in zip(ids, selected, strict=True))
    ):
        return selected, {"status": "scope"}
    keep = set(protected_refs) | (set(ids) - {r["ref_id"] for r in head})
    keep.update(
        r["ref_id"]
        for r in selected
        if any(
            r.get(flag)
            for flag in (
                "implementation_definition_hit",
                "implementation_api_entrypoint_hit",
                "implementation_exact_member_usage_hit",
                "implementation_exact_identifier_text_hit",
            )
        )
    )
    if set(ids[2:]) <= keep:
        return selected, {"status": "protected"}
    wanted = {code._stem(w) for words in clauses for w in words}
    data = {k: code._implementation(row, wanted) for k, row in rows.items()}
    # A local definition may explain a retained call even if it shares few
    # literal words with the question. Never trade away its body.
    keep.update(k for k in ids if data[k].identifiers and len(data[k].lines) > 1)
    counts = Counter(w for item in data.values() for w in item.words)
    weights = {w: 1 + 0.35 * math.log((len(data) + 1) / (1 + counts[w])) for w in wanted}
    references = {w for k in ids for w in code._IDENTIFIER.findall(data[k].content) if len(w) >= 8}
    inputs = {k: Candidate(r["content"][:4096], r["file_path"], float(r["_relevance_score"])) for k, r in rows.items()}
    rankings = []
    for clause, tokens in zip(split_question(query), clauses, strict=True):
        part = {code._stem(w) for w in tokens}
        words = [
            w
            for token in code.re.findall("[A-Za-z]+", code._CAMEL.sub("_", clause))
            for w in sorted(code._body_terms(token))
        ]
        pairs = set(zip(words, words[1:]))
        # A call and a body can contain the very same query terms. A local
        # definition of a named member supplies a distinct implementation cue.
        members = {v.split("::")[-1] for v in tokens if "::" in v}
        evidence = {}
        for k, item in data.items():
            score, qualified = code._support(item, part, pairs, references, weights)
            # Require corroboration in implementation lines. A mention in a
            # filename, file-wide metadata or comment cannot fill a gap alone.
            hits = set().union(*(hit & part for hit, _ in item.lines))
            cues = hits | {"action:" + w for hit, action in item.lines if action for w in hit & part}
            if members.intersection(item.identifiers) and len(item.lines) > 1:
                score += 6
                cues.update("definition:" + n for n in members.intersection(item.identifiers))
            # Prefer a locally named module when its own executable lines
            # also discuss that subject. A path on its own gets no credit.
            stem = rows[k]["file_path"].split("/")[-1].split(".")[0]
            if code._stem(stem) in hits and any(action and code._stem(stem) in line for line, action in item.lines):
                score += 5
            evidence[k] = Support(score, frozenset(cues), qualified and not item.test and len(hits) >= 2)
        rankings.append(evidence)

    def veto(old, new):
        return code._preserve_context(query, wanted, rows, data, ids, old, new)

    order, receipt = propose(query, ids, inputs, rankings, keep, mode="code", veto=veto, native=native)
    # Retain the original objects for existing references.
    original = {r["ref_id"]: r for r in selected}
    return [original.get(k, rows[k]) for k in order], receipt
