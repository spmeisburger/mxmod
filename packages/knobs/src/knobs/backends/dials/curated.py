"""The curated phils: writing them from DIALS's definitions, and reading them.

Per program, three files in `phil/`:
    <program>.phil         the curated parameters: DIALS's paths, types, defaults and help
    <program>.owned.phil   the parameters knobs owns, as string stubs: only their paths matter,
                           so that a user's name can be matched against them
    <program>.keys.json    the curated keys with their type, default and choices, written from the
                           .phil: read by help and shell completion, which mustn't pay for importing
                           iotbx (~80 ms)

Types are written from the converter's attributes, not from phil's text form, which is lossy:
libtbx omits `allow_none=False` (find_spots `filter.max_spot_size` is `int(value_min=1,
allow_none=False)` but prints as `int(value_min=1)`).
"""

from __future__ import annotations

import importlib
import json
from functools import cache
from pathlib import Path
from typing import Any

PHIL_DIR = Path(__file__).with_name("phil")

PROGRAMS = (
    "import",
    "generate_mask",
    "find_spots",
    "index",
    "refine",
    "integrate",
    "report",
    "symmetry",
    "cosym",
    "reindex",
    "scale",
    "merge",
    "export",
)  # fmt: skip  (cosym: symmetry's program for several crystals)


def tables(command: str):
    """The program module: PROGRAM, CURATED, OWNED, ABSENT."""
    return importlib.import_module(f"knobs.backends.dials.programs.{command}")


def matches(pattern: str, path: str) -> bool:
    if pattern.endswith(".*"):
        return path.startswith(pattern[:-1])
    return path == pattern


def owned_option(command: str, path: str) -> str | None:
    """The knobs option that sets an owned path (the most specific pattern), or None."""
    hits = [p for p in tables(command).OWNED if matches(p, path)]
    if not hits:
        return None
    return tables(command).OWNED[max(hits, key=len)]


# --- reading ---------------------------------------------------------------------------------


@cache
def keys(command: str) -> dict[str, dict[str, Any]]:
    """The curated keys: {path: {"type", "default", "choices"?, "multi"?}}, from the manifest.
    Plain JSON, so help and completion stay fast."""
    return json.loads((PHIL_DIR / f"{command}.keys.json").read_text())


def manifest(scope) -> dict[str, dict[str, Any]]:
    """The manifest for a curated phil scope: each key's type, default and choices."""
    out = {}
    for d in scope.all_definitions():
        o = d.object
        entry: dict[str, Any] = {"type": o.type.phil_type}
        words = [str(w) for w in o.words]
        if o.type.phil_type == "choice":
            entry["choices"] = [w.lstrip("*") for w in words]
            chosen = [w.lstrip("*") for w in words if w.startswith("*")]
            entry["multi"] = bool(getattr(o.type, "multi", False))
            entry["default"] = (chosen if entry["multi"] else chosen[0]) if chosen else None
        else:
            text = " ".join(words)
            entry["default"] = None if text == "None" else text
        out[d.path] = entry
    return out


def parse(text: str, source: str | None = None):
    import iotbx.phil

    return iotbx.phil.parse(text, source_info=source)


@cache
def curated_scope(command: str):
    return parse((PHIL_DIR / f"{command}.phil").read_text(), f"{command}.phil")


@cache
def owned_paths(command: str) -> tuple[str, ...]:
    scope = parse((PHIL_DIR / f"{command}.owned.phil").read_text())
    return tuple(d.path for d in scope.all_definitions())


@cache
def matching_scope(command: str):
    """Curated definitions plus owned stubs: what a user's name is matched against."""
    scope = parse((PHIL_DIR / f"{command}.phil").read_text())
    scope.adopt_scope(parse((PHIL_DIR / f"{command}.owned.phil").read_text()))
    return scope


# --- writing ---------------------------------------------------------------------------------


def type_text(converter: Any) -> str:
    """A `.type` value that parses back to an equal converter."""
    text = str(converter)
    try:
        reparsed = parse(f"x = None\n  .type = {text}\n").all_definitions()[0].object.type
        if vars(reparsed) == vars(converter):
            return text
    except Exception:
        pass
    args = ", ".join(f"{k}={v!r}" for k, v in vars(converter).items())
    text = f"{converter.phil_type}({args})"
    reparsed = parse(f"x = None\n  .type = {text}\n").all_definitions()[0].object.type
    if vars(reparsed) != vars(converter):
        raise ValueError(f"can't write type {converter!r} so that it parses back")
    return text


def _quote(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _definition_text(name: str, definition: Any, indent: str) -> list[str]:
    value = " ".join(str(w) for w in definition.words)
    lines = [f"{indent}{name} = {value}", f"{indent}  .type = {type_text(definition.type)}"]
    if definition.multiple:
        lines.append(f"{indent}  .multiple = True")
    if definition.help:
        words = " ".join(definition.help.split())
        lines.append(f"{indent}  .help = {_quote(words)}")
    return lines


def _nest(entries: dict[str, list[str]] | Any, lines: list[str], indent: str) -> None:
    for key, value in entries.items():
        if isinstance(value, dict):
            lines.append(f"{indent}{key} {{")
            _nest(value, lines, indent + "  ")
            lines.append(f"{indent}}}")
        else:
            lines.extend(value(key, indent))


def write_phil(
    paths: list[str], definitions: dict[str, Any], header: str, stub: bool = False
) -> str:
    """Phil text for the given paths, nested by scope, in the order given."""
    tree: dict[str, Any] = {}
    for path in paths:
        *scopes, name = path.split(".")
        node = tree
        for s in scopes:
            node = node.setdefault(s, {})
        if stub:
            node[name] = lambda n, ind: [f"{ind}{n} = None", f"{ind}  .type = str"]
        else:
            node[name] = lambda n, ind, d=definitions[path]: _definition_text(n, d, ind)
    lines = [f"# {line}" if line else "#" for line in header.splitlines()]
    _nest(tree, lines, "")
    return "\n".join(lines) + "\n"


def generate(command: str, dials_version: str) -> tuple[str, str]:
    """Write `<command>.phil` and `<command>.owned.phil` from this DIALS's definitions."""
    from knobs.backends.dials.check import capture, definitions

    t = tables(command)
    defs = definitions(capture(t.PROGRAM).scope)
    missing = [p for p in t.CURATED if p not in defs]
    if missing:
        raise ValueError(f"{t.PROGRAM} has no {', '.join(missing)}")
    owned = [p for p in defs if any(matches(o, p) for o in t.OWNED)]
    header = (
        f"The curated parameters of {t.PROGRAM}: what knobs users may set.\n"
        f"Written by `python -m knobs.backends.dials.curated` from DIALS {dials_version}; don't edit\n"
        f"by hand except help text. The list is CURATED in programs/{command}.py."
    )
    curated = write_phil(list(t.CURATED), defs, header)
    stubs = write_phil(
        owned,
        defs,
        f"The parameters of {t.PROGRAM} that knobs owns, as stubs.\n"
        f"Written by `python -m knobs.backends.dials.curated` from DIALS {dials_version}.",
        stub=True,
    )
    return curated, stubs


def main() -> int:
    from importlib.metadata import version

    dials_version = version("dials")
    PHIL_DIR.mkdir(exist_ok=True)
    for command in PROGRAMS:
        curated, stubs = generate(command, dials_version)
        (PHIL_DIR / f"{command}.phil").write_text(curated)
        (PHIL_DIR / f"{command}.owned.phil").write_text(stubs)
        keys_json = json.dumps(manifest(parse(curated)), indent=2) + "\n"
        (PHIL_DIR / f"{command}.keys.json").write_text(keys_json)
        print(
            f"wrote phil/{command}.phil ({len(tables(command).CURATED)} parameters), .owned.phil and .keys.json"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
