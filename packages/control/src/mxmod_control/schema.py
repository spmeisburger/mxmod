"""Filling a job's results from a schema: each command's keys, as the front end declares them
(FrontEnd.schema), by section. `results` holds the curated values, backend-neutral,
everything the summary box shows: the controller makes it at go with every key present, None, and
fills it from the runner's results (Results). Any other section a result carries (named for the backend)
is the backend's own values the box doesn't show: artifacts of the step that sent them, kept with
it in the record, in the backend's names, not declared here.

A key is set once. An early result is provisional: the program that sent it may send the key
again, early or final, the later value standing (a value shown while a program runs, then as saved). A key marked REFINED may be set again by any later result, for a later step that updates
a value."""

from __future__ import annotations

REFINED = "refined"  # a key a later result may replace
ONCE = "once"

RESULTS = "results"

Schema = dict[str, dict[str, dict[str, str]]]  # command -> {RESULTS: key -> ONCE | REFINED}


def template(command: str, schema: Schema) -> dict[str, dict]:
    """A job's summary at go: its `results`, every key None."""
    return {RESULTS: dict.fromkeys(schema.get(command, {}).get(RESULTS, {}))}


class Results:
    """A job's summary, filled strictly from the runner's results: a key outside the command's
    schema, or one set twice (but by its early sender, or REFINED), is refused (its value not
    kept) and said in `errors`; the job carries on."""

    def __init__(self, command: str, schema: Schema):
        self.command = command
        self.schema = schema.get(command, {RESULTS: {}})
        self.summary = template(command, schema)
        self.set: set[tuple[str, str]] = set()
        self.provisional: dict[tuple[str, str], str] = {}  # key -> the program that sent it early
        self.errors: list[str] = []

    def fill(self, data: dict, program: str, early: bool = False) -> tuple[list[str], dict]:
        """`data` (section → key → value): its `results` into the summary, strictly; the dotted
        keys taken, and the other sections (the step's artifacts)."""
        taken = []
        artifacts = {}
        for section, values in data.items():
            keys = self.schema.get(section) if section == RESULTS else None
            if keys is None or not isinstance(values, dict):
                if section != RESULTS and isinstance(values, dict):
                    artifacts[section] = values
                else:
                    self.errors.append(f"{program}: section {section!r} isn't a dictionary")
                continue
            for key, value in values.items():
                if key not in keys:
                    self.errors.append(
                        f"{program}: {section}.{key} isn't in {self.command}'s results schema"
                    )
                    continue
                at = (section, key)
                if at in self.set and keys[key] != REFINED and self.provisional.get(at) != program:
                    self.errors.append(f"{program}: {section}.{key} was set already")
                    continue
                self.set.add(at)
                if early:
                    self.provisional[at] = program
                else:
                    self.provisional.pop(at, None)
                self.summary.setdefault(section, {})[key] = value
                taken.append(f"{section}.{key}")
        return taken, artifacts
