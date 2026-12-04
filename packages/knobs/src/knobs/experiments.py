"""The record's `experiments`, from a DIALS experiment list: the data sets a job's
results are listed by, and the Images key names."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from mxmod_control.protocol import Job


def load(path: str | Path) -> dict[str, Any]:
    """An experiment list as JSON: an .expt's, or a .rflx's as mxi convert writes the pair from it
    (the experiments with a crystal, when any has one). {} if the file can't be read."""
    try:
        if str(path).endswith(".rflx"):
            from knobs.backends.mxi.rflx import Rflx

            with Rflx(str(path)) as f:
                data = f.experiments()
            exps = data.get("experiment", [])
            if any(e.get("crystal") is not None for e in exps):
                data["experiment"] = [e for e in exps if e.get("crystal") is not None]
            return data
        return json.loads(Path(path).read_text())
    except (OSError, ValueError, KeyError):
        return {}


def experiments(expt: str, cwd: Path, sidecar_dir: Path) -> list[dict[str, Any]]:
    """An experiment list's experiments (experiment_entries), its image paths relative to the
    sidecar's directory; [] if the file can't be read."""
    data = load(cwd / expt)
    if not data:
        return []
    return experiment_entries(
        data, os.path.dirname(os.path.abspath(cwd / expt)), os.path.abspath(sidecar_dir)
    )


def experiment_entries(data: dict[str, Any], where: str, base: str) -> list[dict[str, Any]]:
    """Each experiment of an experiment list (an .expt's JSON, or a .rflx's experiments), in order
    (the order of the record's per-experiment results): its DIALS identifier (new at index, then
    kept: the exact key across jobs), its images (the image set's template, or its first image;
    relative paths, relative to `where`, made relative to `base`) and their range (None for
    stills), and its crystal's index (None before index, and for mxi's experiment of unindexed
    spots)."""
    imagesets, scans = data.get("imageset", []), data.get("scan", [])
    out = []
    for e in data.get("experiment", []):
        imageset = (
            imagesets[e["imageset"]]
            if isinstance(e.get("imageset"), int) and e["imageset"] < len(imagesets)
            else {}
        )
        images = imageset.get("template") or (imageset.get("images") or [None])[0]
        if images and "://" not in images and not os.path.isabs(images):
            images = os.path.relpath(os.path.normpath(os.path.join(where, images)), base)
        scan = (
            scans[e["scan"]] if isinstance(e.get("scan"), int) and e["scan"] < len(scans) else None
        )
        out.append(
            {
                "identifier": e.get("identifier") or None,
                "images": images,
                "range": list(scan["image_range"]) if scan and scan.get("image_range") else None,
                "crystal": e.get("crystal"),
            }
        )
    return out


def at_end(outputs: list[str], job: Job, cwd: Path, sidecar_dir: Path) -> list[dict[str, Any]]:
    """For a job that sent none (export, merge, report; one that failed first): the experiments of
    the .expt it wrote, else of the experiment list it read."""
    from knobs import request

    given = request.of(job).inputs
    expt = next((o for o in outputs if o.endswith(".expt")), None) or next(
        iter(given.experiments or given.rflx), None
    )
    return experiments(expt, cwd, sidecar_dir) if expt else []
