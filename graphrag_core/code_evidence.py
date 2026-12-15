"""Optional clause coverage for code search, after filtering and duplicate control."""

from __future__ import annotations

import re

from graphrag_core.multipart import Evidence, rank_clause, select_evidence, split_question

_MAX_ROWS = 100
_MAX_CHARS = 4096
_SPECIAL = re.compile(r'["“”`]|\b(?:AND|OR|NOT)\b|(?:^|\s)-\S|(?:^|\s)\w+:\S')
_WORDS = re.compile(r"[a-zA-Z][a-zA-Z0-9_]*")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_DEFINITION = re.compile(r"\b(?:def|class|fn|function|func|struct|trait|interface)\s+(\w+)")
_STOP = frozenset(
    """
    about after also and are before can code could does each file for from function
    has have how into its method not out our should that the their then there these
    this through using what when where which who whose why will with would you
""".split()
)


def _terms(text: str) -> set[str]:
    terms = set()
    for word in _WORDS.findall(text):
        if "_" in word or _CAMEL.search(word):
            terms.add(word.lower())
        for part in _CAMEL.sub("_", word).lower().split("_"):
            if len(part) < 3 or part in _STOP:
                continue
            if len(part) > 4 and part.endswith("s") and not part.endswith(("ss", "us", "is")):
                part = part[:-1]
            terms.add(part)
    return terms


def _clauses(query: str) -> list[set[str]]:
    if len(query) > 512 or _SPECIAL.search(query):
        return []
    parts = split_question(query)
    if not 2 <= len(parts) <= 4:
        return []
    wanted = [_terms(part) for part in parts]
    if any(not item for item in wanted) or not set.union(*wanted[1:]) - wanted[0]:
        return []
    return wanted


def candidate_limit(query: str, k: int) -> int:
    """Overfetch only for eligible questions. Never embed or search per clause."""
    return min(_MAX_ROWS, k * 10) if 3 <= k < _MAX_ROWS and _clauses(query) else k


def rerank_code(rows: list[dict], query: str, k: int) -> list[dict]:
    """Reorder a bounded prefix. Preserve every row, reference, filter and hash."""
    limit = candidate_limit(query, k)
    if limit <= k or len(rows) <= k:
        return rows
    # A mixed project/run list may have a per-project allocation or interleaving
    # guarantee. Never trade a slot across these scopes.
    pool = rows[:limit]
    if len({(row.get("project_id"), row.get("run_id")) for row in pool}) > 1:
        return rows
    # Inverse zero-padded ordinals break ties in baseline order, independent of
    # duplicate source paths, chunk numbers and backend-specific IDs.
    keyed = {f"{_MAX_ROWS - i:03d}": row for i, row in enumerate(pool)}
    visible = list(keyed)[:k]
    clauses = _clauses(query)
    features = []
    protected = set()
    for i, (key, row) in enumerate(keyed.items()):
        content = (row.get("content") or "")[:_MAX_CHARS]
        terms = _terms(content)
        definitions = {name.lower() for name in _DEFINITION.findall(content)}
        if i < k and any(
            row.get(flag)
            for flag in (
                "implementation_definition_hit",
                "implementation_api_entrypoint_hit",
                "implementation_exact_member_usage_hit",
                "implementation_exact_identifier_text_hit",
            )
        ):
            protected.add(key)
        features.append((key, terms, definitions, 1 + 0.35 / (i + 1)))

    def score(wanted: set[str]):
        for key, terms, definitions, prior in features:
            hits = wanted & terms
            if not hits:
                continue
            exact = bool(hits & definitions)
            yield Evidence(
                key, frozenset(hits), ("definition",) if exact else (), bonus=3 if exact else 0, weight=prior
            )

    selected, added = select_evidence(
        visible,
        (rank_clause(score(part)) for part in clauses),
        protected=protected,
        minimum=2.5,
        margin=1.1,
        accept=lambda _, row: len(row.terms) >= 2 or bool(row.signals),
    )
    if not added:
        return rows
    keep = set(selected)
    return [keyed[key] for key in selected] + [row for key, row in keyed.items() if key not in keep] + rows[limit:]
