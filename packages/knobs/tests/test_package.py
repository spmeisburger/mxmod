import tomllib
from pathlib import Path

import knobs


def test_version():
    """The installed version is pyproject.toml's (reinstall after changing it: pixi install)."""
    pyproject = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())
    assert knobs.__version__ == pyproject["project"]["version"]
