"""A front end's configuration, as it hands it to the shared machinery's entry points (the
controller, the tools): everything that differs between front ends. Passed explicitly, as a
kernel spec is to Jupyter's client: control never imports a front end."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mxmod_control.protocol import Job


@dataclass(frozen=True)
class FrontEnd:
    name: str  # the command (`knobs`): messages, the record's name (`knobs.<command>.jsonl`)
    distribution: str  # its package (`mxmod-knobs`), for its version
    # the version of what it puts in a record (`knobs-results/1`): its results, experiments, artifacts
    results_format: str
    runner: tuple[str, ...]  # the command that starts a job's runner (`python -m knobs.runner`)
    schema: dict[str, dict[str, dict[str, str]]]  # each command's results schema (schema.py)
    renderers: dict[str, Callable[[dict[str, Any]], list[str]]]  # each command's summary box
    images_key: frozenset[str] = frozenset()  # the commands whose box starts with the Images key
    stem_files: tuple[str, ...] = ()  # the files a stem names, whichever backend wrote them
    # default output names: inputs named PREFIX_<one> suggest --prefix
    data_outputs: tuple[str, ...] = ()
    # the variables recorded as set: they change what a backend does
    environment: tuple[str, ...] = ()
    # `env`'s backends
    env_sections: Callable[[], list[tuple[str, list[tuple[str, str]]]]] = field(default=list)
    # the record's experiments for a job whose backend sent none: (outputs written, the job, its
    # directory, the record's) -> the experiments
    experiments_at_end: Callable[[list[str], Job, Path, Path], list[dict[str, Any]]] | None = None

    def record_name(self, command: str) -> str:
        return f"{self.name}.{command}.jsonl"
