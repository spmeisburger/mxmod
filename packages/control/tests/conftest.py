"""Control's fixtures: strict results with a pinned machine, and the toy front end's fake runner."""

import json

import pytest


@pytest.fixture
def fake_runner(monkeypatch):
    """Returns a function that configures the fake runner (fake_runner.py)."""

    def configure(**config):
        monkeypatch.setenv("FAKE_RUNNER", json.dumps({"record": "toy.fake.jsonl", **config}))

    configure()
    return configure


@pytest.fixture(autouse=True)
def strict_results(monkeypatch):
    """A result outside its command's schema, or set twice, fails the test's job (schema.py)."""
    monkeypatch.setenv("MXMOD_STRICT_RESULTS", "1")
    # the machine, pinned: plans and their snapshots don't depend on the machine running the tests
    monkeypatch.setenv("MXMOD_CORES", "8")
    monkeypatch.setenv("MXMOD_MEMORY", str(16 * 2**30))
