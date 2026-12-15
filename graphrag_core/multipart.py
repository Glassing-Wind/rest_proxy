"""Clause-level evidence ranking for bounded, already authorized search results.

The adapters own tokenization, hard exclusions and provenance. This layer never
reads a corpus, changes a row or infers relationships from co-occurrence.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
import math
import re

# A conjunction inside a symbol, a proper name or a list is not another question.
_FOLLOWUP = re.compile(
    r"(?:\band\s+|[?;]\s+)(?:(?:in|at|by|from|for)\s+)?(?=what\b|which\b|how\b|why\b|who\b|when\b|where\b|whose\b)",
    re.I,
)


def split_question(query: str) -> tuple[str, ...]:
    """Only split explicit English follow-ups. Adapters additionally check query syntax."""
    if not query.rstrip().endswith("?"):
        return ()
    parts = tuple(_FOLLOWUP.split(query))
    return parts if len(parts) > 1 and all(part.strip() for part in parts) else ()


@dataclass(frozen=True, slots=True)
class Evidence:
    """Matched features for one eligible row and one clause, without raw text."""

    key: str
    terms: frozenset[str]
    signals: tuple[str, ...] = ()
    downweight: frozenset[str] = frozenset()
    bonus: float = 0.0
    weight: float = 1.0


@dataclass(frozen=True, slots=True)
class Match:
    score: float
    row: Evidence


def rank_clause(rows: Iterable[Evidence]) -> list[Match]:
    """Apply local inverse document frequency and adapter-supplied evidence cues."""
    pool = [row for row in rows if row.terms]
    df = Counter(term for row in pool for term in row.terms)
    ranked = []
    for row in pool:
        lexical = sum(
            (1 + math.log((len(pool) + 1) / (1 + df[word])) * 0.35)
            * (0.35 if word.isdigit() or word in row.downweight else 1)
            for word in sorted(row.terms)
        )
        ranked.append(Match((lexical + row.bonus) * row.weight, row))
    return sorted(ranked, key=lambda hit: (hit.score, hit.row.key), reverse=True)


def select_evidence(
    visible: Sequence[str],
    rankings: Iterable[Sequence[Match]],
    *,
    protected: Iterable[str] = (),
    minimum: float = 6,
    margin: float = 1.1,
    accept: Callable[[int, Evidence], bool] | None = None,
) -> tuple[list[str], dict[str, tuple[int, Evidence]]]:
    """Keep distinct clause winners within the existing budget, with at most two swaps.

    Pin every already visible winner before replacing anything, even when the
    corresponding clause occurs later. Clause numbers in receipts start at 1.
    """
    selected = list(visible)
    added: dict[str, tuple[int, Evidence]] = {}
    if len(selected) < 3:
        return selected, added
    pinned = set(protected) | {selected[0]}
    options: dict[str, tuple[int, Evidence]] = {}
    for clause, ranked in enumerate(rankings, 1):
        if not ranked:
            continue
        best = ranked[0]
        key = best.row.key
        if key in visible:
            pinned.add(key)
            continue
        previous = next((hit.score for hit in ranked if hit.row.key in visible), 0)
        if key in pinned or best.score <= max(minimum, previous * margin):
            continue
        if accept is None or accept(clause, best.row):
            options.setdefault(key, (clause, best.row))
    for key, proof in options.items():
        drops = [
            k
            for k in reversed(visible)
            if k in selected and k not in pinned and (k != visible[1] or (len(options) > 1 and added))
        ]
        if not drops or len(added) == 2:
            break
        selected.remove(drops[0])
        selected.append(key)
        added[key] = proof
    return selected, added
