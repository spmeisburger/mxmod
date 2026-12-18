"""The sequencer reads records only: it imports no front end, nor what a backend needs."""

import ast
from pathlib import Path

SOURCE = Path(__file__).parents[1] / "src" / "mxmod_sequencer"
OUTSIDE = ("knobs", "jacks", "dials", "dxtbx", "cctbx", "iotbx", "mdx2", "mxi", "mxeq")


def test_imports_no_front_end():
    found = {}
    for path in sorted(SOURCE.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            names = (
                [a.name for a in node.names]
                if isinstance(node, ast.Import)
                else [node.module]
                if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module
                else []
            )
            leaks = [n for n in names if n.split(".")[0] in OUTSIDE]
            if leaks:
                found[path.name] = leaks
    assert found == {}
