"""Control never imports a front end, nor DIALS. Its tests hold to it too, through the toy front
end."""

import ast
import json
import subprocess
import sys
from pathlib import Path

CONTROL = Path(__file__).parents[1] / "src" / "mxmod_control"
TESTS = Path(__file__).parent


def _imports(path: Path) -> set[str]:
    """Every module a file imports, anywhere in it (functions too)."""
    found = set()
    for node in ast.walk(ast.parse(path.read_text(), str(path))):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.add(node.module)
    return found


def _outside(modules: set[str]) -> set[str]:
    return {
        m
        for m in modules
        if m.split(".")[0] in ("knobs", "jacks", "dials", "dxtbx", "cctbx", "iotbx", "mdx2")
    }


def test_control_imports_no_front_end():
    files = sorted(CONTROL.glob("*.py"))
    assert files
    leaks = {f.name: sorted(_outside(_imports(f))) for f in files}
    assert {k: v for k, v in leaks.items() if v} == {}


def test_control_tests_import_no_front_end():
    leaks = {f.name: sorted(_outside(_imports(f))) for f in sorted(TESTS.glob("*.py"))}
    assert {k: v for k, v in leaks.items() if v} == {}


def test_importing_control_loads_no_front_end():
    """Every module of control, imported in a fresh process, brings in no front end."""
    names = [
        f"mxmod_control.{f.stem}" for f in sorted(CONTROL.glob("*.py")) if f.stem != "__init__"
    ]
    code = f"import importlib, json, sys; [importlib.import_module(n) for n in {names!r}]; print(json.dumps(sorted(sys.modules)))"
    loaded = set(
        json.loads(
            subprocess.run(
                [sys.executable, "-c", code], check=True, capture_output=True, text=True
            ).stdout
        )
    )
    assert _outside(loaded) == set()
