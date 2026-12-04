"""Relative image paths with mxi.

The checked mxi releases (PATHS_FROM_CWD) read an image set's relative paths from the working
directory, not the file's own, and copy them into their outputs as written. dxtbx resolves them
against the file's directory, and knobs writes them relative to it (knobs/paths.py), so:
- mxi find and integrate, which open the images, are refused an input in another directory whose
  image paths are relative (`elsewhere`);
- after each program that writes a .rflx, its image paths are rewritten relative to the .rflx's
  directory, resolved against the directory of the input they came from (`rewrite`), before mxi
  convert writes the pair from it.
"""

from __future__ import annotations

import json
import os

from knobs.backends.mxi.rflx import Rflx, _h5py
from knobs.paths import IMAGESET_PATH_KEYS

# mxi releases (major.minor) that read relative image paths from the working directory and copy
# them through as written
PATHS_FROM_CWD = ("1.3",)

PATCH = "rflx_relative_paths"


def applies(mxi_version: str | None) -> bool:
    return mxi_version is not None and ".".join(mxi_version.split(".")[:2]) in PATHS_FROM_CWD


def _relative(path) -> bool:
    if not isinstance(path, str) or not path or "://" in path:
        return False
    return not os.path.isabs(os.path.expanduser(os.path.expandvars(path)))


def _same_directory(a: str, b: str) -> bool:
    try:
        return os.path.samefile(a or ".", b or ".")
    except OSError:
        return os.path.abspath(a or ".") == os.path.abspath(b or ".")


def imagesets(path: str) -> list[dict]:
    """The image sets of an .expt or a .rflx; [] where it can't be read."""
    try:
        if path.endswith(".rflx"):
            with Rflx(path) as f:
                return f.experiments().get("imageset") or []
        with open(path) as f:
            return json.load(f).get("imageset") or []
    except (OSError, ValueError, KeyError):
        return []


def experiments_input(inputs: list[str]) -> list[str]:
    """The inputs a program takes its image sets from: the .rflx files, else the .expt files."""
    return [f for f in inputs if f.endswith(".rflx")] or [f for f in inputs if f.endswith(".expt")]


def _paths(imageset: dict) -> list:
    found = [imageset.get(k) for k in IMAGESET_PATH_KEYS]
    return [p for p in found + list(imageset.get("images") or []) if p]


def elsewhere(path: str, program: str) -> str | None:
    """The error for an input mxi would read its images wrongly from: in another directory, with
    relative image paths."""
    directory = os.path.dirname(path)
    if _same_directory(directory, "."):
        return None
    if not any(_relative(p) for s in imagesets(path) for p in _paths(s)):
        return None
    return (
        f"{path}: in another directory, with image paths relative to it; {program} reads them from the "
        f"working directory. Run in {directory}, or use the DIALS backend"
    )


def _counts(sources: list[str]) -> list[tuple[str, int]]:
    return [(os.path.dirname(s), len(imagesets(s))) for s in sources]


def _source_directories(sources: list[str], n: int) -> list[str]:
    """The directory each of the output's n image sets came from: one input directory for all, or,
    from several (mxi combine), each input's image sets in turn, as combine appends them."""
    directories = {os.path.abspath(os.path.dirname(s)) for s in sources}
    if len(directories) == 1:
        return [os.path.dirname(sources[0])] * n
    counts = _counts(sources)
    if sum(c for _, c in counts) != n:
        raise ValueError(
            f"{n} image sets written, {sum(c for _, c in counts)} read from {', '.join(sources)}: "
            "which came from where is unknown"
        )
    return [d for d, c in counts for _ in range(c)]


def _rewritten(path: str, source: str, target: str) -> str:
    if not _relative(path):
        return path
    absolute = os.path.normpath(
        os.path.join(os.path.abspath(source or "."), os.path.expanduser(os.path.expandvars(path)))
    )
    return os.path.relpath(absolute, os.path.abspath(target or "."))


def _set_text(h5py, group, name: str, value: str) -> None:
    """A string member of a .rflx group replaced, as mxi writes strings (scalar, UTF-8)."""
    if name in group.attrs:
        group.attrs[name] = value
    else:
        del group[name]
        group.create_dataset(name, data=value, dtype=h5py.string_dtype())


def rewrite(rflx: str, sources: list[str]) -> bool:
    """The .rflx's relative image paths rewritten relative to its directory, each resolved against
    the directory of the input it came from; True if any changed. Absolute paths and URLs stay."""
    target = os.path.dirname(rflx)
    with Rflx(rflx) as f:
        sets = f.experiments().get("imageset") or []
    if not sets or not sources:
        return False
    directories = _source_directories(sources, len(sets))
    if all(_same_directory(d, target) for d in set(directories)):
        return False
    changes: list[tuple[int, str, object]] = []
    for i, (imageset, source) in enumerate(zip(sets, directories)):
        for key in IMAGESET_PATH_KEYS:
            old = imageset.get(key)
            if _relative(old) and (new := _rewritten(old, source, target)) != old:
                changes.append((i, key, new))
        images = imageset.get("images") or []
        new_images = [_rewritten(p, source, target) for p in images]
        if new_images != list(images):
            changes.append((i, "images", new_images))
    if not changes:
        return False
    h5py = _h5py()
    with h5py.File(rflx, "r+") as f:
        group = f["experiments/imageset"]
        for i, key, new in changes:
            member = group[str(i)]
            if isinstance(new, str):
                _set_text(h5py, member, key, new)
            else:
                _set_list(h5py, member, key, new)
    return True


def _set_list(h5py, group, name: str, values: list[str]) -> None:
    """A list of strings in a .rflx: an array of strings, or a list group (`0`, `1`, …)."""
    if name in group.attrs:
        group.attrs[name] = values
        return
    obj = group[name]
    if isinstance(obj, h5py.Group):
        for i, value in enumerate(values):
            _set_text(h5py, obj, str(i), value)
        return
    del group[name]
    group.create_dataset(name, data=values, dtype=h5py.string_dtype())
