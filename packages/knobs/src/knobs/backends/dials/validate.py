"""Validating backend parameters against the curated phil.

Each `key=value` and each parameter file, in the user's order, is matched against the curated
parameters plus the paths knobs owns, with ambiguity an error. Curated values are converted by
their types. What passes is handed to DIALS as `full.path=value`, never as the user's short form
or file: DIALS would resolve a short name against its larger scope.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from knobs.backends.dials import curated

_WHERE = re.compile(r"\s*\((command line argument|input line \d+|.*line \d+)\)\s*$")


@dataclass
class Validated:
    args: list[str] = field(default_factory=list)  # full.path=value, in order
    params: list[dict[str, str]] = field(default_factory=list)  # with sources, for the sidecar
    errors: list[str] = field(default_factory=list)


def _owned_message(command: str, path: str) -> str:
    option = curated.owned_option(command, path)
    if option is None:
        option = ""
    if option.startswith("--"):
        return f"{path} is set by knobs; use {option}"
    return f"{path} is set by knobs" + (f"; {option}" if option else "")


def _unsupported(command: str, name: str) -> str:
    program = curated.tables(command).PROGRAM
    return f"{name} is not a knobs parameter for {command}; see knobs {command} --help, or run {program} directly"


def _clean(error: Exception) -> str:
    return _WHERE.sub("", str(error)).strip()


def _value(definition: Any) -> str:
    return " ".join(str(w) for w in definition.words)


def _check_values(command: str, source_scope, where: str) -> str | None:
    try:
        curated.curated_scope(command).fetch(source=source_scope).extract()
    except Exception as e:
        return f"{where}{_clean(e)}"
    return None


def validate(command: str, backend_args: list[dict[str, str]], cwd: Path) -> Validated:
    out = Validated()
    owned = set(curated.owned_paths(command))
    curated_paths = {d.path for d in curated.curated_scope(command).all_definitions()}
    interpreter = curated.matching_scope(command).command_line_argument_interpreter(
        assume_when_ambiguous=False
    )

    for arg in backend_args:
        if arg["kind"] == "phil":
            text = arg["value"]
            name = text.split("=", 1)[0].strip()
            try:
                scope = interpreter.process(arg=text)
            except Exception as e:
                message = _clean(e)
                if message.startswith("Unknown command line parameter definition"):
                    out.errors.append(_unsupported(command, name))
                elif "mbiguous" in message:
                    out.errors.append(f"{name} is ambiguous: {message}")
                else:
                    out.errors.append(f"{text}: {message}")
                continue
            definitions = scope.all_definitions()
            bad = [d.path for d in definitions if d.path in owned]
            if bad:
                out.errors.extend(_owned_message(command, p) for p in bad)
                continue
            if error := _check_values(command, scope, ""):
                out.errors.append(error)
                continue
            for d in definitions:
                value = _value(d.object)
                out.args.append(f"{d.path}={value}")
                out.params.append({"key": d.path, "value": value, "source": "cli"})
        else:
            name = arg["value"]
            try:
                from knobs.backends.dials.curated import parse

                scope = parse((cwd / name).read_text(), name)
            except Exception as e:
                out.errors.append(f"{name}: {_clean(e)}")
                continue
            file_errors = []
            for d in scope.all_definitions():
                line = d.object.words[0].line_number if d.object.words else "?"
                where = f"{name}, line {line}: "
                if d.path in curated_paths:
                    continue
                if d.path in owned:
                    file_errors.append(where + _owned_message(command, d.path))
                else:
                    file_errors.append(where + _unsupported(command, d.path))
            if not file_errors and (error := _check_values(command, scope, f"{name}: ")):
                file_errors.append(error)
            if file_errors:
                out.errors.extend(file_errors)
                continue
            for d in scope.all_definitions():
                value = _value(d.object)
                out.args.append(f"{d.path}={value}")
                out.params.append({"key": d.path, "value": value, "source": f"file:{name}"})
    return out
