"""Inputs: short forms and signature checks.

A positional argument ending in `.expt` or `.refl` (or a backend's own file: mxi's `.rflx`) is a
file, taken at face value. Anything else is a stem: it expands to the existing `<stem>.expt` /
`<stem>.refl` that the command reads. A backend with its own file (backends.py) reads it, given one
stem of a command reading a pair, if it exists (mxi's `.rflx`, keeping its history), and the runner
says it chose; the checks read the experiment list in it. (`import` takes images instead.)
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from knobs import backends
from knobs.backends import OWN_FILES, STEM_FILES
from knobs.commands import Command, Signature
from mxmod_control.options import UsageError

REFERENCE_EXTENSIONS = (".mtz", ".cif", ".mmcif", ".pdb")  # reindex --reference files


@dataclass
class Inputs:
    experiments: list[str] = field(default_factory=list)
    reflections: list[str] = field(default_factory=list)
    images: list[str] = field(default_factory=list)  # import only
    # the backend's own file (mxi's .rflx), read in place of the pair
    rflx: list[str] = field(default_factory=list)
    # several data sets, some given as .rflx: each, its .rflx or its .expt, in the order given
    sets: list[str] = field(default_factory=list)

    @property
    def files(self) -> list[str]:
        return [*self.images, *self.rflx, *self.experiments, *self.reflections]


_NEEDS = {
    Signature.IMAGES: "image files or templates",
    Signature.EXPT: "an experiments file",
    Signature.PAIR: "an experiments file and a reflections file",
    Signature.PAIR_OR_EXPT: "an experiments file, and optionally a reflections file",
    Signature.PAIRS: "one or more pairs of experiments and reflections files",
}


def _exists(cwd: Path, name: str) -> bool:
    return (cwd / name).is_file()


def _expand(command: Command, arg: str, cwd: Path) -> list[str]:
    sig = command.signature
    if arg.endswith(OWN_FILES):
        if not _exists(cwd, arg):
            raise UsageError(f"no such file: {arg}")
        return [arg]
    if arg.endswith((".expt", ".refl")):
        if arg.endswith(".refl") and not sig.reads_reflections:
            raise UsageError(f"{command.name} reads no reflections file; got {arg}")
        if not _exists(cwd, arg):
            raise UsageError(f"no such file: {arg}")
        return [arg]
    candidates = [arg + ".expt"]
    if sig.reads_reflections:
        candidates.append(arg + ".refl")
    found = [c for c in candidates if _exists(cwd, c)]
    if not found:
        raise UsageError(f"no {' or '.join(candidates)} (from {arg!r})")
    return found


def resolve(command: Command, positionals: list[str], cwd: Path, backend: str = "dials") -> Inputs:
    """Expand stems and check the command's signature; with a backend that has its own file
    (mxi), one stem of a command reading a pair means that file where there is one."""
    own = backends.backend(backend).own
    sig = command.signature
    if sig is Signature.IMAGES:
        if not positionals:
            raise UsageError(f"{command.name} needs {_NEEDS[sig]} (e.g. {command.example})")
        return Inputs(images=list(positionals))

    if not positionals:
        raise UsageError(f"{command.name} needs {_NEEDS[sig]} (e.g. {command.example})")

    inputs = Inputs()
    own_files = [a for a in positionals if a.endswith(OWN_FILES)]
    if own_files:
        ext = os.path.splitext(own_files[0])[1]
        if ext != own:
            raise UsageError(
                f"{own_files[0]}: an {backends.owner(ext)} file, which {backend} can't read; give the pair (its stem)"
            )
        if not sig.reads_reflections or (len(positionals) != 1 and sig is not Signature.PAIRS):
            raise UsageError(
                f"{command.name}: a {ext} is the whole input, the experiments and reflections; got {' '.join(positionals)}"
            )
    if own and sig.reads_reflections and (len(positionals) == 1 or sig is Signature.PAIRS):
        # each stem on its own: the backend's own file where there is one (the runner says
        # so); a stem without one, its pair
        found = Inputs()
        for arg in positionals:
            if not arg.endswith(STEM_FILES) and _exists(cwd, arg + own):
                found.rflx.append(arg + own)
                found.sets.append(arg + own)
                continue
            for name in _expand(command, arg, cwd):
                if name.endswith(OWN_FILES):
                    found.rflx.append(name)
                    found.sets.append(name)
                elif name.endswith(".expt"):
                    found.experiments.append(name)
                    found.sets.append(name)
                else:
                    found.reflections.append(name)
        if found.rflx:
            if len(found.sets) == 1:
                found.sets = []
            return found
    stems = [a for a in positionals if not a.endswith(STEM_FILES)]
    if sig in (Signature.PAIR, Signature.PAIR_OR_EXPT) and len(stems) == 2 == len(positionals):
        # two stems for one pair, in either order: the experiments from the one that has only
        # experiments (reimported, masked), the reflections from the other. Anything else
        # (two full pairs: two data sets, perhaps) is left to the signature check, which refuses it.
        expt_only = [
            s for s in stems if _exists(cwd, s + ".expt") and not _exists(cwd, s + ".refl")
        ]
        if len(expt_only) == 1:
            other = stems[1] if expt_only[0] == stems[0] else stems[0]
            if _exists(cwd, other + ".refl"):
                return Inputs(experiments=[expt_only[0] + ".expt"], reflections=[other + ".refl"])
    for arg in positionals:
        for name in _expand(command, arg, cwd):
            if name.endswith(OWN_FILES):
                inputs.rflx.append(name)
            else:
                (inputs.experiments if name.endswith(".expt") else inputs.reflections).append(name)
    if inputs.rflx:
        return inputs

    n_expt, n_refl = len(inputs.experiments), len(inputs.reflections)
    ok = {
        Signature.EXPT: n_expt == 1 and n_refl == 0,
        Signature.PAIR: n_expt == 1 and n_refl == 1,
        Signature.PAIR_OR_EXPT: n_expt == 1 and n_refl <= 1,
        Signature.PAIRS: n_expt >= 1 and n_expt == n_refl,
    }[sig]
    if not ok:
        raise UsageError(_signature_message(command, inputs, cwd))
    return inputs


def _signature_message(command: Command, inputs: Inputs, cwd: Path) -> str:
    got = inputs.experiments + inputs.reflections
    got_text = f"{got[0]} only" if len(got) == 1 else ", ".join(got)
    lines = [f"{command.name} needs {_NEEDS[command.signature]}; got {got_text}."]
    expt_only = inputs.experiments and not inputs.reflections
    if expt_only and command.signature in (Signature.PAIR, Signature.PAIRS):
        stem = inputs.experiments[0][: -len(".expt")]
        if _exists(cwd, stem + ".refl"):
            lines.append(
                f"  To {command.name} both:  knobs {command.name} {stem}    (expands to {stem}.expt + {stem}.refl)"
            )
        if command.expt_only_hint:
            lines.append(command.expt_only_hint)
            lines.append(
                f"  If that's what you need: {command.program} {inputs.experiments[0]} ..."
            )
    lines.append(f"  e.g. {command.example}")
    return "\n".join(lines)


@dataclass(frozen=True)
class Reference:
    """reindex --reference: a file (MTZ/mmCIF/PDB), or a DIALS pair given by stem."""

    files: tuple[str, ...]

    @property
    def is_dials(self) -> bool:
        return len(self.files) == 2


def resolve_reference(value: str, cwd: Path) -> Reference:
    if value.lower().endswith(REFERENCE_EXTENSIONS):
        if not _exists(cwd, value):
            raise UsageError(f"--reference: no such file: {value}")
        return Reference((value,))
    if value.endswith((".expt", ".refl")):
        stem = value.rsplit(".", 1)[0]
        raise UsageError(
            f"--reference: give a DIALS reference as a stem: --reference {stem} (for {stem}.expt + {stem}.refl)"
        )
    expt, refl = value + ".expt", value + ".refl"
    missing = [f for f in (expt, refl) if not _exists(cwd, f)]
    if missing:
        raise UsageError(
            f"--reference {value}: no {' or '.join(missing)}; a reference is an MTZ, mmCIF or PDB file, "
            "or a DIALS pair given by stem"
        )
    return Reference((expt, refl))
