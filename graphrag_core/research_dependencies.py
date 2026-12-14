"""Read-only impact analysis for research evidence dependencies."""

from collections import defaultdict, deque
from collections.abc import Iterable


def _check_id(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Expected a nonempty evidence ID")
    return value


def affected_claims(
    changed_ids: Iterable[str],
    dependencies: Iterable[tuple[str, str]],
) -> dict[str, tuple[str, ...]]:
    """Map downstream IDs to a shortest dependency path from a changed ID.

    Supply only (parent, child) links where the child relies on the parent.
    Exclude analogies, shared topics and other non-evidentiary links upstream.
    Paths include both endpoints. Changed IDs are roots and never result keys.
    Cycles terminate and equal-length paths break ties by lexical ID order.
    A returned ID needs review. The path alone cannot establish a false claim.
    """
    if isinstance(changed_ids, (str, bytes)):
        raise ValueError("Supply changed IDs as a collection")
    roots = {_check_id(item) for item in changed_ids}
    if not roots:
        return {}

    children: dict[str, set[str]] = defaultdict(set)
    for link in dependencies:
        if not isinstance(link, (tuple, list)) or len(link) != 2:
            raise ValueError("Expected a (parent, child) pair")
        parent, child = link
        children[_check_id(parent)].add(_check_id(child))

    pending = deque(sorted(roots))
    paths: dict[str, tuple[str, ...]] = {}
    while pending:
        parent = pending.popleft()
        for child in sorted(children.get(parent, ())):
            if child in roots or child in paths:
                continue
            paths[child] = (*paths.get(parent, (parent,)), child)
            pending.append(child)
    return paths
