"""Optional clause coverage for code search, after filtering and duplicate control."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import json
import re

from graphrag_core.multipart import Evidence, rank_clause, select_evidence, split_question

_MAX_ROWS = 100
_MAX_CHARS = 4096
# A qualified Rust path (including turbofish) is ordinary code, not a field filter.
_SPECIAL = re.compile(r'["“”`]|\b(?:AND|OR|NOT)\b|(?:^|\s)-\S|(?:^|\s)\w+:(?!:(?:[^\W\d]|<))\S')
_TURBOFISH = re.compile(r"::<[^<>?\n]{1,128}>(?=::\w)")
_QUALIFIED = re.compile(r"\b([A-Za-z_]\w*::[A-Za-z_]\w*)\b(?!::\w)")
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
            if part in {"id", "ids"}:
                terms.add("id")
                continue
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
    wanted = [_terms(part) | set(_QUALIFIED.findall(_TURBOFISH.sub("", part))) for part in parts]
    if any(not item for item in wanted) or not set.union(*wanted[1:]) - wanted[0]:
        return []
    return wanted


def candidate_limit(query: str, k: int) -> int:
    """Overfetch only for eligible questions. Never embed or search per clause."""
    return min(_MAX_ROWS, k * 10) if 3 <= k < _MAX_ROWS and _clauses(query) else k


def _symbol_terms(row: dict, content: str) -> tuple[set[str], bool]:
    """Use only chunk-local identifiers. File-wide symbol lists can leak across sibling definitions."""
    meta = row.get("_meta")
    if not isinstance(meta, Mapping):
        meta = row.get("metadata")
        if isinstance(meta, str) and len(meta) <= 32768:
            try:
                meta = json.loads(meta)
            except (ValueError, RecursionError):
                meta = None
    context = meta.get("context_path", ()) if isinstance(meta, Mapping) else ()
    parent = context[-1] if isinstance(context, (list, tuple)) and context else None
    enclosing = _terms(parent[:256]) if isinstance(parent, str) else set()
    # Rust can emit a declaration and a body in separate chunks. A bare
    # signature is useful for navigation but weak evidence for how code works.
    definitions = _DEFINITION.findall(content)
    header = len(definitions) == 1 and content.rstrip().endswith((":", "{"))
    if not header:
        for name in definitions:
            enclosing.update(_terms(name))
    return enclosing, header


@dataclass(slots=True)
class HybridHead:
    """Per-request observer for the native short search, before reciprocal-rank fusion."""

    limit: int
    protected_refs: frozenset[str] = frozenset()

    def observe(self, vector: Sequence[str], text: Sequence[str]) -> None:
        # Preserve leading complementary evidence even when only one modality
        # recognizes it. A result in both lists already has two votes in fusion.
        # Reserve at most one slot per modality, leaving room for new evidence.
        protected = set()
        for channel, other in ((vector, text), (text, vector)):
            for ref in channel[:2]:
                if ref not in other:
                    protected.add(ref)
                    break
        self.protected_refs = frozenset(protected)


def _local_rust_parser():
    # Retrieval must also work on clients without native parsers. Never
    # fetch a grammar as a side effect of issuing a search.
    try:
        import tree_sitter_language_pack as ts

        if "rust" in ts.downloaded_languages():
            return ts.get_parser("rust")
    except (ImportError, AttributeError, RuntimeError, OSError, ValueError):
        pass
    return None


def _rust_methods(parser, content: str) -> set[str]:
    """Only credit a Type::method pair witnessed in one local impl block."""
    methods = set()
    try:
        root = parser.parse(content.encode()).root_node
    except (TypeError, ValueError, RuntimeError):
        # Partial snippets must remain retrievable without structural credit.
        return methods
    for impl in root.named_children:
        if impl.type != "impl_item":
            continue
        owner = impl.child_by_field_name("type")
        body = impl.child_by_field_name("body")
        if owner is None or body is None:
            continue
        if owner.type == "generic_type":
            owner = owner.child_by_field_name("type")
        if owner is None or owner.type != "type_identifier":
            continue
        for fn in body.named_children:
            if fn.type != "function_item" or fn.has_error:
                continue
            name = fn.child_by_field_name("name")
            if name is not None and fn.child_by_field_name("body") is not None:
                methods.add(f"{owner.text.decode()}::{name.text.decode()}")
    return methods


def rerank_code(rows: list[dict], query: str, k: int, *, protected_refs: frozenset[str] = frozenset()) -> list[dict]:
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
    paths = {term for clause in clauses for term in clause if "::" in term}
    parser = _local_rust_parser() if paths and any((r.get("file_path") or "").endswith(".rs") for r in pool) else None
    features = []
    protected = set()
    for i, (key, row) in enumerate(keyed.items()):
        content = (row.get("content") or "")[:_MAX_CHARS]
        terms = _terms(content)
        symbols, header = _symbol_terms(row, content)
        if (
            parser is not None
            and (row.get("file_path") or "").endswith(".rs")
            and "impl" in content
            and "fn" in content
        ):
            symbols.update(paths & _rust_methods(parser, content))
        terms.update(symbols)
        if i < k and protected_refs and row.get("ref_id") in protected_refs:
            protected.add(key)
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
        features.append((key, terms, symbols, (0.6 if header else 1.0) + 0.35 / (i + 1)))

    def score(wanted: set[str]):
        for key, terms, symbols, prior in features:
            hits = wanted & terms
            if not hits:
                continue
            relevant = hits & symbols
            exact = any("::" in name or "_" in name or len(name) >= 8 for name in relevant)
            bonus = (3 if exact else 0) + min(3, len(relevant))
            yield Evidence(key, frozenset(hits), ("symbol",) if exact else (), bonus=bonus, weight=prior)

    rankings = [rank_clause(score(part)) for part in clauses]
    # A strong new hit for one clause must not evict the best visible
    # implementation for another. Body and signature have distinct references.
    for ranked in rankings:
        current = next((m for m in ranked if m.row.key in visible), None)
        if current:
            protected.add(current.row.key)
    selected, added = select_evidence(
        visible,
        rankings,
        protected=protected,
        minimum=2.5,
        margin=1.1,
        accept=lambda _, row: len(row.terms) >= 2 or bool(row.signals),
    )
    if not added:
        return rows
    keep = set(selected)
    return [keyed[key] for key in selected] + [row for key, row in keyed.items() if key not in keep] + rows[limit:]
