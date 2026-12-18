"""The lane layout: small cases drawn exactly, and on random DAGs, the edges read back from the
drawing are the graph's, no more and no fewer."""

import random

import pytest

from mxmod_sequencer import lanes


def drawn(graph):
    return [f"{text:<16}{n}".rstrip() for text, n in lanes.draw(list(graph), lambda n: graph[n])]


def test_fan_in_and_a_chain():
    graph = {"x1": [], "x2": [], "i1": ["x1"], "i2": ["x2"], "j": ["i1", "i2"], "k": ["j"]}
    assert drawn(graph) == [
        "•               x1",
        "└─•             i1",
        "• │             x2",
        "└─│─•           i2",
        "  └─┴─•         j",
        "      └─•       k",
    ]


def test_crossing():
    graph = {0: [], 1: [0], 2: [0, 1], 3: [1, 2], 4: [2, 0], 5: [1]}
    assert drawn(graph) == [
        "•               0",
        "├─•             1",
        "├─┼─•           2",
        "│ ├─┼─•         3",
        "└─│─┴───•       4",
        "  └─•           5",
    ]


def test_every_node_with_parents_is_joined_by_a_line():
    for text, node in lanes.draw(list(range(6)), lambda n: [n - 1] if n else []):
        assert node == 0 or text.endswith("─" + lanes.NODE)


def test_a_new_chain_never_hangs_below_a_finished_one():
    assert drawn({"a": [], "b": ["a"], "c": [], "d": ["c"]}) == [
        "•               a",
        "└─•             b",
        "•               c",
        "└─•             d",
    ]


def test_order_is_topological_ties_as_given():
    graph = {"late": ["early"], "early": [], "other": []}
    assert lanes.order(list(graph), lambda n: graph[n]) == ["early", "late", "other"]


def test_order_is_depth_first():
    """A chain is placed whole before the next root; a join, once its last parent is placed."""
    graph = {"a": [], "b": [], "a1": ["a"], "b1": ["b"], "a2": ["a1"], "j": ["a1", "b1"]}
    assert lanes.order(list(graph), lambda n: graph[n]) == ["a", "a1", "a2", "b", "b1", "j"]


def test_a_cycle_is_drawn_without_its_back_edge():
    graph = {"a": ["b"], "b": ["a"], "c": []}
    rows = lanes.draw(list(graph), lambda n: graph[n])
    assert [n for _, n in rows] == ["c", "a", "b"]


def read_back(rows):
    """The edges a reader sees: a node is a child of the lane it sits on, and of each lane joined
    to it by a junction."""
    owner: dict[int, object] = {}
    edges = set()
    for text, node in rows:
        cells = {c // 2: ch for c, ch in enumerate(text) if c % 2 == 0}
        for c in list(owner):
            if cells.get(c, " ") in " ─":
                del owner[c]  # its lane ended in the row above
        x = next(c for c, ch in cells.items() if ch == lanes.NODE)
        for c, ch in cells.items():
            if c == x and c in owner:
                edges.add((owner[c], node))
            elif ch in "└┘├┤┴┼":
                edges.add((owner[c], node))
                if ch in "└┘┴":
                    del owner[c]
        owner[x] = node
    return edges


@pytest.mark.parametrize("seed", range(200))
def test_random_dags_read_back_exactly(seed):
    rng = random.Random(seed)
    n = rng.randint(1, 25)
    nodes = list(range(n))
    rng.shuffle(nodes)  # given in any order: draw sorts them
    graph = {
        v: rng.sample(range(v), rng.randint(0, min(v, 3))) if v and rng.random() < 0.8 else []
        for v in range(n)
    }
    rows = lanes.draw(nodes, lambda v: graph[v])
    assert sorted(v for _, v in rows) == sorted(nodes)
    assert read_back(rows) == {(p, v) for v in graph for p in graph[v]}


def test_parts():
    graph = {"a": [], "b": ["a"], "c": [], "d": ["c", "e"], "e": []}
    assert lanes.parts(list(graph), lambda n: graph[n]) == [["a", "b"], ["c", "d", "e"]]


def test_marks():
    graph = {"f": [], "j": ["f"]}
    rows = lanes.draw(list(graph), lambda n: graph[n], lambda n: "○" if n == "f" else lanes.NODE)
    assert [text for text, _ in rows] == ["○", "└─•"]
