"""Optional clause coverage for code search, after filtering and duplicate control."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
import json
import math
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
    wide_ranks: dict[str, int] = field(default_factory=dict)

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


def rerank_code(
    rows: list[dict],
    query: str,
    k: int,
    *,
    protected_refs: frozenset[str] = frozenset(),
    wide_ranks: Mapping[str, int] | None = None,
) -> list[dict]:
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
    selected, _ = select_evidence(
        visible,
        rankings,
        protected=protected,
        minimum=2.5,
        margin=1.1,
        accept=lambda _, row: len(row.terms) >= 2 or bool(row.signals),
    )
    if wide_ranks:
        selected = _recover(query, clauses, keyed, visible, selected, protected, wide_ranks)
    if selected == visible:
        return rows
    keep = set(selected)
    return [keyed[key] for key in selected] + [row for key, row in keyed.items() if key not in keep] + rows[limit:]


_TEST = re.compile(r"(?m)^[ \t]*(?:#\[(?:\w+::)?test\]|@Test|def test_|func Test[A-Z])")
_IDENTIFIER = re.compile(r"\b[A-Za-z_][A-Za-z_0-9]*\b")
_NON_BODY = (
    "#",
    "//",
    "/*",
    "* ",
    "import ",
    "from ",
    "use ",
    "package ",
    "pub use ",
    "pub(crate) use ",
    "log.",
    "logger.",
    "trace!",
    "debug!",
    "info!",
    "print(",
    'f"',
    "f'",
)


def _stem(word: str) -> str:
    # Light inflection matching for natural-language questions. Keep identifiers intact.
    if len(word) <= 5 or "_" in word or word.endswith(("string", "using")):
        return word
    if word.endswith(("ed", "ing")):
        root = word[:-2] if word.endswith("ed") else word[:-3]
        if len(root) > 3 and root[-1] == root[-2]:
            root = root[:-1]
        return root.rstrip("e")
    return word.removesuffix("e")


def _body_terms(text: str) -> set[str]:
    return {_stem(w) for w in _terms(re.sub(r"(?<=[a-zA-Z])[0-9]+", " ", text))}


def _instructions(text: str):
    """Heuristic line filter, not a language parser. Never modify citation contents."""
    quote = None
    for line in text.splitlines():
        line = line.strip()
        if quote:
            if quote in line:
                quote = None
            continue
        if line.startswith(('"""', "'''")):
            if line[:3] not in line[3:]:
                quote = line[:3]
            continue
        if len(line) >= 3 and not line.startswith(_NON_BODY):
            yield line


@dataclass(slots=True)
class _Implementation:
    content: str
    lines: list[tuple[set[str], bool]]
    identifiers: list[str]
    symbols: set[str]
    path: set[str]
    words: set[str]
    test: bool


def _implementation(row: dict, wanted: set[str]) -> _Implementation:
    text = (row.get("content") or "")[:_MAX_CHARS]
    metadata = row.get("metadata")
    context = metadata.get("context_path") if isinstance(metadata, Mapping) else ()
    parents = [s[:256] for s in context[-4:] if isinstance(s, str)] if isinstance(context, (list, tuple)) else []
    code = list(_instructions(text))
    content = "\n".join(code)
    names = _DEFINITION.findall(content)
    return _Implementation(
        content,
        [(_body_terms(line) & wanted, any(cue in line for cue in (" = ", "return ", "if ", "."))) for line in code],
        names,
        _body_terms(" ".join(parents + names)) & wanted,
        _body_terms((row.get("file_path") or "")[:1024].rsplit(".", 1)[0]) & wanted,
        _body_terms(text) & wanted,
        bool(_TEST.search(text)),
    )


def _support(item, part, pairs, references, weights):
    """Prefer query terms clustered in an implementation over file-wide mentions."""

    def total(hits):
        return sum(weights[w] for w in sorted(hits))

    lines = [tokens & part for tokens, _ in item.lines]
    union = set().union(*lines)
    top = action = close = 0
    for i, hits in enumerate(lines):
        if not hits:
            continue
        strength = total(hits)
        top = max(top, strength)
        if item.lines[i][1]:
            action = max(action, strength)
        close = max(close, total(set().union(*lines[i : i + 4])))
    symbols = item.symbols & part
    path = item.path & part
    exact = any("_" in w or len(w) >= 9 for w in symbols)
    referenced = any(name in references and _body_terms(name) & part for name in item.identifiers)
    phrase = any(
        tuple(t for w in _CAMEL.sub("_", name).split("_") for t in sorted(_body_terms(w))) in pairs
        for name in item.identifiers
    )
    score = (
        total(union | symbols)
        + 1.5 * action
        + 0.3 * top
        + 0.2 * close
        + 0.6 * total(symbols)
        + 0.35 * total(path)
        + 0.15 * total(item.words & part)
        + 3 * (exact + referenced + phrase)
    )
    return score * (0.55 if item.test else 1), len(union | symbols | path) >= 2 and top > 1.5


def _preserve_context(
    query: str,
    wanted: set[str],
    keyed: Mapping[str, dict],
    data: Mapping[str, _Implementation],
    selected: Sequence[str],
    drop: str,
    add: str,
) -> bool:
    """Veto a late swap when it would break useful context around the retained citations."""
    old, new = data[drop], data[add]
    # Shape and file locality alone cannot make an unrelated row useful.
    if len(old.words | old.symbols) < 2 or not (old.symbols or old.words - old.path):
        return False
    kept = [key for key in selected if key != drop]
    paths = Counter(keyed[key].get("file_path") for key in kept if keyed[key].get("file_path"))
    src, dst = keyed[drop].get("file_path"), keyed[add].get("file_path")

    # A split declaration is useful when it actually owns a retained body.
    # Another function in the same file can share several query terms.
    if src and len(old.lines) == len(old.identifiers) == 1 and old.content.endswith((":", "{")):
        for key in kept:
            row = keyed[key]
            if row.get("file_path") != src:
                continue
            metadata = row.get("metadata")
            parents = metadata.get("context_path") if isinstance(metadata, Mapping) else None
            if isinstance(parents, (tuple, list)) and old.identifiers[0] in parents[-4:]:
                return True

    def names(text: str) -> set[str]:
        return {w for w in _IDENTIFIER.findall(text) if len(w) >= 6 and ("_" in w or _CAMEL.search(w))}

    def anchors(item: _Implementation) -> set[str]:
        return names(item.content) | set(item.identifiers)

    # A shared name like get_user_id is stronger than another mention of "user".
    shared = anchors(new) & set().union(*(anchors(data[key]) for key in kept))
    linked = any(len(_body_terms(name) & wanted) >= 2 for name in shared)

    def example(item: _Implementation) -> bool:
        return item.test or any(line.startswith("async def test_") for line in item.content.splitlines())

    if example(old) and not example(new) and not linked:
        return True
    if not src or not dst or src == dst:
        return False

    def explicit(key: str) -> set[str]:
        text = (keyed[key].get("content") or "")[:_MAX_CHARS]
        if text.startswith("// File:"):
            text = text.partition("\n")[2]
        return names(text)

    # Include documentation references, but allow a linked implementation to
    # replace an incidental mention outside executable code or a definition.
    missing = (names(query) & explicit(drop)) - explicit(add)
    if missing and (not linked or old.identifiers or missing & anchors(old)):
        return True

    # Avoid concentrating the results on one subject of a comparison or
    # leaving a coherent group of excerpts for an isolated match elsewhere.
    majority = len(kept) // 2
    if paths[src] and paths[dst] > majority and old.path - new.path:
        return True

    def actions(item: _Implementation) -> set[str]:
        return set().union(*(hits for hits, action in item.lines if action))

    novel = actions(new) - set().union(*(actions(data[key]) for key in kept))
    if not paths[dst] and paths[src] > majority and not novel:
        return True
    if linked:
        return False
    if old.identifiers and not paths[dst]:
        return True
    return not novel and (bool(actions(old)) or paths[src] > paths[dst])


def _recover(query, clauses, keyed, visible, selected, protected, wide_ranks):
    """Fill weak slots from the same verified pool. No extra queries or expanded spans."""
    promoted = set(selected) - set(visible)
    # Keep every earlier promotion, clause winner, channel safeguard and exact hit.
    replaceable = (set(visible) & set(selected)) - protected - {visible[0]}
    if len(promoted) >= 2 or not replaceable:
        return selected
    ranks = {key: wide_ranks.get(row["ref_id"], _MAX_ROWS + 1) for key, row in keyed.items()}
    wanted = {_stem(w) for part in clauses for w in part}
    data = {key: _implementation(row, wanted) for key, row in keyed.items()}
    counts = Counter(word for item in data.values() for word in item.words)
    weights = {w: 1 + 0.35 * math.log((len(data) + 1) / (1 + counts[w])) for w in wanted}
    references = {w for key in visible for w in _IDENTIFIER.findall(data[key].content) if len(w) >= 8}
    support = dict.fromkeys(replaceable, 0.0)
    proposals = {}
    for clause, tokens in zip(split_question(query), clauses, strict=True):
        part = {_stem(w) for w in tokens}
        words = [w for token in re.findall("[A-Za-z]+", _CAMEL.sub("_", clause)) for w in sorted(_body_terms(token))]
        pairs = set(zip(words, words[1:]))
        scores = {key: _support(item, part, pairs, references, weights) for key, item in data.items()}
        best = max(selected, key=lambda key: scores[key][0])
        for key in replaceable:
            support[key] = max(support[key], scores[key][0] / max(1, scores[best][0]))

        def vote(key):
            return scores[key][0] * (1 + 0.5 / (1 + ranks[key] / len(visible)))

        more = [key for key in keyed if key not in visible and key not in selected and scores[key][1]]
        if not more:
            continue
        more.sort(key=vote, reverse=True)
        winner = more[0]
        ratio = vote(winner) / max(7, vote(best))
        if ratio < 0.55:
            continue
        # A clear lead over other challengers matters only with adequate absolute support.
        runner_up = max(6, vote(more[1]) if len(more) > 1 else 0)
        strength = ratio + min(0.3, 0.5 * (vote(winner) / runner_up - 1))
        if best not in visible:
            strength *= 0.75
        if strength >= 0.75 and strength > proposals.get(winner, (0,))[0]:
            # Require at least 50% more support for this part than the row being displaced.
            improves = {key for key in replaceable if scores[winner][0] >= 1.5 * scores[key][0]}
            proposals[winner] = strength, improves

    drops = sorted(replaceable, key=lambda key: (support[key] + 1 / ranks[key] + 0.5 / (visible.index(key) + 1), key))
    # At most one additional swap and never more than two across both passes.
    for additional in sorted(proposals, key=lambda key: (proposals[key][0], key), reverse=True):
        strength, improves = proposals[additional]
        for key in drops:
            if key not in improves:
                continue
            # A leading wide hit needs a stronger case for removal than an ordinary tail hit.
            if strength > 1.25 or support[key] < 0.5 or (ranks[key] > 3 and strength > support[key]):
                # A veto ends the pass. Never displace another citation instead.
                if _preserve_context(query, wanted, keyed, data, selected, key, additional):
                    return selected
                return [prior for prior in selected if prior != key] + [additional]
    return selected
