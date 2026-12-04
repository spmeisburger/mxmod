"""`knobs import` inputs.

Each positional input is one of:
    template     a name with one run of `#` (name_#####.cbf): a sweep, with --image-range
    master       an HDF5/NeXus file (.h5, .hdf5, .nxs) that isn't a data file: a sweep
    data file    an Eiger data file (name_data_000001.h5): listed with its master, it fixes the range
    image file   anything else: an explicitly listed image; the files define the range

Rules: one range for every sweep; a range is required unless the files are listed or the range comes
from listed data files; directories are rejected (an untracked directory could change meaning as
files appear); every named file must exist.

Or a range for each sweep, as xia2's `image=`: a template or master with
`:START:END` (inclusive, from 1), and `:CHUNK` to split it into sweeps of CHUNK images
(`x_master.h5:1:3600:900`: four). One crystal's sweeps (one file is one sample): each imported on
its own, then combined (dials.combine_experiments). Every input ranged, or none.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from mxmod_control.options import UsageError

HDF5_EXTENSIONS = (".h5", ".hdf5", ".nxs")
_DATA_FILE = re.compile(r"_data_\d+\.h5$")
_HASHES = re.compile(r"#+")


@dataclass
class ImageInputs:
    templates: list[str] = field(default_factory=list)
    masters: list[str] = field(default_factory=list)
    data_files: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)


def classify(args: list[str], cwd: Path) -> ImageInputs:
    out = ImageInputs()
    for arg in args:
        path = cwd / arg
        if path.is_dir():
            raise UsageError(
                f"{arg} is a directory; give a template (e.g. {arg.rstrip('/')}/name_#####.cbf), "
                "a master file, or the image files"
            )
        if "#" in os.path.basename(arg):
            if len(_HASHES.findall(os.path.basename(arg))) != 1:
                raise UsageError(f"{arg}: a template has one run of '#'")
            out.templates.append(arg)
            continue
        if not path.is_file():
            raise UsageError(f"no such file: {arg}")
        if _DATA_FILE.search(arg):
            out.data_files.append(arg)
        elif arg.lower().endswith(HDF5_EXTENSIONS):
            out.masters.append(arg)
        else:
            out.files.append(arg)
    return out


_RANGED = re.compile(r"^(?P<path>.+?):(?P<first>\d+):(?P<last>\d+)(?::(?P<chunk>\d+))?$")


@dataclass(frozen=True)
class Sweep:
    """A sweep given with its range: a template or a master, images first to last."""

    path: str
    first: int
    last: int


def sweeps(args: list[str]) -> list[Sweep] | None:
    """The sweeps of inputs given with ranges (PATH:START:END[:CHUNK]), chunks unrolled into sweeps
    of CHUNK images (the last one shorter); None if no input has a range."""
    parsed = [(a, _RANGED.match(a)) for a in args]
    if not any(m for _, m in parsed):
        return None
    unranged = [a for a, m in parsed if not m]
    if unranged:
        raise UsageError(
            f"{unranged[0]}: give every input its range (PATH:START:END), or none (and --image-range)"
        )
    out = []
    for arg, m in parsed:
        assert m is not None
        first, last = int(m["first"]), int(m["last"])
        if not 1 <= first <= last:
            raise UsageError(f"{arg}: expected 1 <= START <= END")
        chunk = int(m["chunk"]) if m["chunk"] else last - first + 1
        if not 1 <= chunk <= last - first + 1:
            raise UsageError(f"{arg}: CHUNK is images per sweep, 1 to {last - first + 1}")
        out += [
            Sweep(m["path"], s, min(s + chunk - 1, last)) for s in range(first, last + 1, chunk)
        ]
    return out


def check_sweeps(given: list[Sweep], image_range: tuple[int, int] | None, cwd: Path) -> None:
    """Sweeps given with ranges: templates and masters only, every image of a template's range
    there (a master's data files are checked by the runner: hdf5.covering)."""
    if image_range:
        raise UsageError("the inputs give their ranges (PATH:START:END); drop --image-range")
    for sweep in given:
        kind = classify([sweep.path], cwd)
        if kind.data_files or kind.files:
            raise UsageError(
                f"{sweep.path}: a range goes with a template (name_#####.cbf) or an HDF5 master"
            )
        for template in kind.templates:
            missing = [
                n
                for n in range(sweep.first, sweep.last + 1)
                if not (cwd / template_file(template, n)).is_file()
            ]
            if missing:
                raise UsageError(
                    f"{template}:{sweep.first}:{sweep.last}: no {template_file(template, missing[0])}"
                    + (f", … ({len(missing)} missing)" if len(missing) > 1 else "")
                )


def template_file(template: str, number: int) -> str:
    run = _HASHES.search(os.path.basename(template)).group()
    head, tail = os.path.split(template)
    return os.path.join(head, tail.replace(run, f"{number:0{len(run)}d}", 1))


def check(images: ImageInputs, image_range: tuple[int, int] | None, cwd: Path) -> None:
    """The rules above, before anything runs."""
    sweeps = images.templates + images.masters
    if images.files and (sweeps or images.data_files):
        raise UsageError(
            "list image files, or give templates or HDF5 masters (with --image-range), not both; "
            "import them separately"
        )
    if images.files:
        if image_range:
            raise UsageError("the listed image files define the range; drop --image-range")
        return
    if images.data_files:
        if not images.masters:
            raise UsageError(
                "HDF5 data files are listed without their master; add it, e.g. name_master.h5"
            )
        if images.templates:
            raise UsageError(
                "a range from HDF5 data files applies to masters only; import the templates separately"
            )
        if image_range:
            raise UsageError("the listed HDF5 data files define the range; drop --image-range")
        return
    if not image_range:
        example = sweeps[0] if sweeps else "name_#####.cbf"
        raise UsageError(
            f"import needs --image-range A,B (e.g. knobs import {example} --image-range 1,720)"
        )
    first, last = image_range
    for template in images.templates:
        missing = [
            n for n in range(first, last + 1) if not (cwd / template_file(template, n)).is_file()
        ]
        if missing:
            shown = ", ".join(template_file(template, n) for n in missing[:3])
            more = f", … ({len(missing)} of {last - first + 1} missing)" if len(missing) > 3 else ""
            raise UsageError(f"--image-range {first},{last}: no {shown}{more}")


def files_for(images: ImageInputs, image_range: tuple[int, int] | None) -> list[str]:
    """The files a job reads, for the sidecar: each template's images in range, masters, data
    files and listed files."""
    out = []
    for template in images.templates:
        first, last = image_range
        out += [template_file(template, n) for n in range(first, last + 1)]
    return out + images.masters + images.data_files + images.files
