"""A DAG drawn in lanes: one node a row, in depth-first topological order. A node with children left to place
keeps a vertical lane open below it; each later node sits right of its parents' lanes, joined to
them by a horizontal connector, so every edge into a node is a line ending at it. Lines may cross.

    •               x1
    └─•             i1
    • │             x2
    └─│─•           i2   (i1's lane crossed)
      └─┴─•         j    (i1's last child, and i2's)
          ├─•       k
          └─┴─•     m    (j's and k's)

A node never takes the column a node has just left, below which it would seem to hang.
"""

from __future__ import annotations

from collections.abc import Callable, Hashable, Sequence

NODE = "•"
# (up, down, left, right) → the junction where a parent's lane meets a connector
_JUNCTIONS = {
    (True, True, True, True): "┼",
    (True, True, False, True): "├",
    (True, True, True, False): "┤",
    (True, False, True, True): "┴",
    (True, False, False, True): "└",
    (True, False, True, False): "┘",
}


def order[N: Hashable](nodes: Sequence[N], parents: Callable[[N], Sequence[N]]) -> list[N]:
    """Topological and depth-first: after a node, the children it made ready (all their parents
    placed), before anything else; otherwise in the order given. Nodes on a cycle come last."""
    position = {n: i for i, n in enumerate(nodes)}
    waiting = {n: {p for p in parents(n) if p in position and p != n} for n in nodes}
    children: dict[N, list[N]] = {n: [] for n in nodes}
    for n in nodes:
        for p in sorted(waiting[n], key=position.__getitem__):
            children[p].append(n)
    # a stack, its top the next node: the roots, first given on top
    stack = sorted((n for n in nodes if not waiting[n]), key=position.__getitem__, reverse=True)
    placed: list[N] = []
    while stack:
        n = stack.pop()
        placed.append(n)
        ready = []
        for c in children[n]:
            waiting[c].discard(n)
            if not waiting[c]:
                ready.append(c)
        stack += sorted(ready, key=position.__getitem__, reverse=True)
    done = set(placed)
    return placed + [n for n in nodes if n not in done]


def parts[N: Hashable](nodes: Sequence[N], parents: Callable[[N], Sequence[N]]) -> list[list[N]]:
    """The nodes in connected parts, each in the order given, the parts by their first node."""
    root = {n: n for n in nodes}

    def find(n: N) -> N:
        while root[n] != n:
            root[n] = root[root[n]]
            n = root[n]
        return n

    for n in nodes:
        for p in parents(n):
            if p in root:
                root[find(n)] = find(p)
    grouped: dict[N, list[N]] = {}
    for n in nodes:
        grouped.setdefault(find(n), []).append(n)
    return list(grouped.values())


def draw[N: Hashable](
    nodes: Sequence[N],
    parents: Callable[[N], Sequence[N]],
    mark: Callable[[N], str] = lambda n: NODE,
) -> list[tuple[str, N]]:
    """(the row's drawing, its node, drawn as `mark` gives it), in `order`. An edge to a node
    placed earlier (a cycle) is left out."""
    rows = order(nodes, parents)
    row = {n: i for i, n in enumerate(rows)}
    # the parents each node is drawn from, and how many children each still waits for
    drawn = {
        n: [p for p in dict.fromkeys(parents(n)) if p in row and row[p] < row[n]] for n in rows
    }
    pending = {n: 0 for n in rows}
    for n in rows:
        for p in drawn[n]:
            pending[p] += 1
    lanes: list[N | None] = []
    out: list[tuple[str, N]] = []
    left = -1  # the column of the row above's node, if it has no children
    for n in rows:
        joined = {c for c, s in enumerate(lanes) if s is not None and s in drawn[n]}
        for c in joined:
            pending[lanes[c]] -= 1  # type: ignore[index]
        # the first free column right of its parents' lanes (they end in this row, if they end)
        after = max(joined, default=-1)
        # never the column a node has just left: it would seem to hang from it
        avoid = left
        free = [c for c, s in enumerate(lanes) if s is None and c > after and c != avoid]
        end = max(len(lanes), after + 1)
        x = free[0] if free else end + (end == avoid)
        while len(lanes) <= x:
            lanes.append(None)
        span = [*joined, x]
        lo, hi = min(span), max(span)
        cells = []
        for c, s in enumerate(lanes):
            if c == x:
                cells.append(mark(n))
            elif c in joined:
                cells.append(_JUNCTIONS[(True, pending[s] > 0, c > lo, c < hi)])  # type: ignore[index]
            elif s is not None:
                cells.append("│")
            else:
                cells.append("─" if lo < c < hi else " ")
        text = "".join(cell + ("─" if lo <= c < hi else " ") for c, cell in enumerate(cells))
        out.append((text.rstrip(), n))
        for c in joined:
            if pending[lanes[c]] == 0:  # type: ignore[index]
                lanes[c] = None
        lanes[x] = n if pending[n] > 0 else None
        left = x if lanes[x] is None else -1
        while lanes and lanes[-1] is None:
            lanes.pop()
    return out
