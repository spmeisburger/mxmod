"""The package passes mypy ([tool.mypy] in pyproject.toml)."""

import subprocess
import sys
from pathlib import Path

import pytest


def test_mypy():
    pytest.importorskip("mypy", reason="needs mypy (the pixi environment)")
    root = Path(__file__).parents[1]
    result = subprocess.run(
        [sys.executable, "-m", "mypy"], cwd=root, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stdout + result.stderr
