"""Image paths in .expt files, relative to the .expt.

Image paths keep the form the user gave: relative paths stay relative (to each .expt), absolute
paths stay absolute. The DIALS runner does this inside dxtbx, as DIALS reads and writes. After the
steps, the DIALS backend checks every .expt the job wrote and, as a safety net, makes relative any
absolute path the user didn't give (backends/dials/runner.py).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

IMAGESET_PATH_KEYS = ("template", "mask", "gain", "pedestal", "dx", "dy")


def _rewrite(imagesets: list[dict], rel) -> bool:
    changed = False
    for imageset in imagesets:
        for key in IMAGESET_PATH_KEYS:
            if imageset.get(key):
                new = rel(imageset[key])
                changed |= new != imageset[key]
                imageset[key] = new
        if imageset.get("images"):
            new = [rel(p) for p in imageset["images"]]
            changed |= new != imageset["images"]
            imageset["images"] = new
    return changed


def _is_url(path: str) -> bool:
    return "://" in path


def relative_imageset_paths(
    imagesets: list[dict], directory: str, keep: set[str] = frozenset()
) -> bool:
    """Make serialized imageset paths relative to `directory`, except those in `keep` (absolute
    paths the user gave); True if any changed.

    Relative paths in memory are relative to the working directory, as dxtbx holds them.
    `abspath`, not `realpath`: symlinks the user made are kept.
    """
    directory = os.path.abspath(directory)

    def rel(path):
        if not path or _is_url(path):
            return path
        absolute = os.path.abspath(path)
        if absolute in keep:
            return absolute
        return os.path.relpath(absolute, directory)

    return _rewrite(imagesets, rel)


def absolute_paths(expt: Path) -> list[str]:
    """Absolute imageset paths in an .expt file."""
    data = json.loads(expt.read_text())
    found = []
    for imageset in data.get("imageset", []):
        for key in IMAGESET_PATH_KEYS:
            if imageset.get(key) and os.path.isabs(imageset[key]):
                found.append(imageset[key])
        found += [p for p in imageset.get("images") or [] if os.path.isabs(p)]
    return found


def make_relative(expt: Path, keep: set[str] = frozenset()) -> bool:
    """Rewrite absolute imageset paths relative to the .expt's directory, except those in `keep`;
    True if rewritten."""
    data = json.loads(expt.read_text())
    directory = os.path.dirname(os.path.abspath(expt))

    def rel(path):
        if not path or _is_url(path) or not os.path.isabs(path) or os.path.normpath(path) in keep:
            return path
        return os.path.relpath(path, directory)

    if not _rewrite(data.get("imageset", []), rel):
        return False
    tmp = expt.with_name(f".{expt.name}.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    os.replace(tmp, expt)
    return True
