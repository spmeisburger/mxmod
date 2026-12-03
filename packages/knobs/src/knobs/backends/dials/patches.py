"""Runtime patches to DIALS.

They are applied before any DIALS command module is imported: some modules copy values at import
(integration does `from dials.util.system import MEMORY_LIMIT`).
"""

from __future__ import annotations

import sys

FIRED: set[str] = set()  # patches that took effect during the run

# Whether each patch can make a program's outputs differ from what the program alone would write:
# where a script reproducing the job without knobs would differ. The help printout
# and the memory limit change how a program runs, not what it writes (the memory limit sizes
# integration's blocks and its processes; DIALS's results don't depend on them).
CHANGES_OUTPUTS = {
    "print_help": False,
    "memory_limit": False,
    "expt_untrusted": True,  # each image set's untrusted regions kept in the .expt
    "expt_relative_paths": True,  # image paths written relative to the job's directory
    "reindex_reference": True,  # a reference in the data's Laue group accepted, compared merged
}
# Patches that say when they take effect (FIRED); the others are in effect throughout
TRACKED = {"print_help", "expt_untrusted", "expt_relative_paths"}


def patch_print_help(program: str) -> None:
    """A DIALS program that finds no usable input prints its help and exits 0.

    Knobs always passes inputs and handles --help itself, so any help printout during a job means
    failure: say so and exit 2. Patched on DIALS's parser base class, so it covers every program.
    """
    from dials.util import options

    def print_help(self, file=None):
        FIRED.add("print_help")
        sys.stdout.flush()
        sys.stderr.write(f"knobs: error: {program} found no usable input\n")
        sys.exit(2)

    options.ArgumentParserBase.print_help = print_help


def patch_memory_limit(requested: int) -> tuple[int, str | None]:
    """Set DIALS's memory limit (used by integration) to min(requested, available).

    Returns the limit set and a warning when the request exceeds what the system reports.
    """
    from dials.util import system

    available = system.memory_limit()
    effective = min(requested, available)
    warning = None
    if requested > available:
        warning = (
            f"--max-memory {requested / 2**30:.1f}G exceeds the {available / 2**30:.1f}G available; "
            f"using {available / 2**30:.1f}G"
        )
    system.MEMORY_LIMIT = effective
    return effective, warning


# Image paths that stay absolute: absolute where they were read (or where the user gave them, at
# import). Everything else is written relative to the job directory.
KEEP_ABSOLUTE: set[str] = set()

# Each image set's untrusted regions (mxi's mask: shapes on the detector), by the image set's paths,
# as read from the .expt files this job loaded; None where two disagreed.
UNTRUSTED: dict[tuple[str, str], list | None] = {}
_MISSING = object()


def _imageset_key(entry: dict, directory: str | None = None) -> tuple[str, str] | None:
    """An image set's identity in an .expt: its template, or its first image, made absolute (as
    dxtbx resolves them: relative to the .expt's directory)."""
    import os

    for kind, path in (
        ("template", entry.get("template")),
        ("images", (entry.get("images") or [None])[0]),
    ):
        if path:
            if "://" in path:
                return (kind, path)
            path = os.path.expanduser(os.path.expandvars(path))
            return (kind, os.path.normpath(os.path.abspath(os.path.join(directory or "", path))))
    return None


def patch_untrusted(override: list | None = None) -> None:
    """Image sets keep their `untrusted` key (mxi's regions) through DIALS.

    dxtbx doesn't model the key, so DIALS drops it when it writes an .expt. Read side: the wrapper
    on `ExperimentListDict.__init__` remembers each image set's regions by its paths. Write side:
    `ExperimentList.to_dict` puts them back on the image sets with the same paths; `override`
    (generate_mask's regions, as applied) replaces them on every image set, as its pixel mask
    replaces any earlier one. Applied before `patch_relative_paths`, so it sees absolute paths.
    """
    import logging

    from dxtbx.model import ExperimentList
    from dxtbx.model.experiment_list import ExperimentListDict

    original_init = ExperimentListDict.__init__

    def __init__(self, obj, check_format=True, directory=None):
        original_init(self, obj, check_format=check_format, directory=directory)
        for entry in self._obj.get("imageset") or []:
            if not isinstance(entry, dict) or "untrusted" not in entry:
                continue
            key = _imageset_key(entry, directory)
            if key is None:
                continue
            if key in UNTRUSTED and UNTRUSTED[key] != entry["untrusted"]:
                UNTRUSTED[key] = None  # two inputs disagree about the same images
            else:
                UNTRUSTED.setdefault(key, entry["untrusted"])

    ExperimentListDict.__init__ = __init__

    original_to_dict = ExperimentList.to_dict
    warned: set = set()

    def to_dict(self):
        result = original_to_dict(self)
        for entry in result.get("imageset", []):
            if override is not None:
                entry["untrusted"] = override
                FIRED.add("expt_untrusted")
                continue
            key = _imageset_key(entry)
            shapes = UNTRUSTED.get(key, _MISSING) if key else _MISSING
            if shapes is None:
                if key not in warned:
                    warned.add(key)
                    logging.getLogger("dials").warning(
                        "knobs: the inputs give different untrusted regions for %s; none written",
                        key[1],
                    )
            elif shapes is not _MISSING:
                entry["untrusted"] = shapes
                FIRED.add("expt_untrusted")
        return result

    ExperimentList.to_dict = to_dict


# Modules that bind dxtbx's resolve_path by name (`from dxtbx.serialize.filename import resolve_path`).
RESOLVE_PATH_MODULES = (
    "dxtbx.serialize.filename",
    "dxtbx.model.experiment_list",
    "dxtbx.serialize.imageset",
)


def keep_absolute(paths) -> None:
    """Paths the user gave as absolute (import's inputs): written absolute."""
    import os

    KEEP_ABSOLUTE.update(
        os.path.abspath(p)
        for p in paths
        if os.path.isabs(os.path.expanduser(os.path.expandvars(p)))
    )


def patch_relative_paths(job_directory: str) -> None:
    """Image paths keep the form the user gave, patched inside dxtbx.

    Read side: dxtbx resolves every path it reads from an .expt through `resolve_path`, which makes
    a stored relative path absolute, but returns it as stored where nothing is found there (images
    not present): it would then be taken from the working directory. The wrapper resolves it against
    the .expt's directory either way, and remembers the paths that were stored absolute.

    Write side: dxtbx's `ExperimentList.to_dict` writes the in-memory paths (all absolute after
    reading; `abspath` explicitly for mask, gain, pedestal, dx, dy). The wrapper writes those
    remembered as absolute unchanged and the rest relative to the job directory. Not `as_json`: it
    walks the call stack to record the calling program in the file's history.
    """
    import importlib
    import os

    from dxtbx.model import ExperimentList

    from knobs.paths import relative_imageset_paths

    filename = importlib.import_module("dxtbx.serialize.filename")
    original_resolve = filename.resolve_path

    def resolve_path(path, directory=None):
        result = original_resolve(path, directory=directory)
        if not path or not result or "://" in path:
            return result
        expanded = os.path.expanduser(os.path.expandvars(path))
        if os.path.isabs(expanded):
            KEEP_ABSOLUTE.add(os.path.abspath(result))
        elif result == path and directory:
            result = os.path.abspath(os.path.join(directory, expanded))
        return result

    for name in RESOLVE_PATH_MODULES:
        module = importlib.import_module(name)
        if getattr(module, "resolve_path", None) is original_resolve:
            module.resolve_path = resolve_path

    original_to_dict = ExperimentList.to_dict

    def to_dict(self):
        result = original_to_dict(self)
        relative_imageset_paths(result.get("imageset", []), job_directory, keep=KEEP_ABSOLUTE)
        FIRED.add("expt_relative_paths")
        return result

    ExperimentList.to_dict = to_dict


# The DIALS releases (major.minor) whose dials.reindex refuses a reference in another space group of
# the data's Laue group: dials/dials pull request 3355, backported (backports/reindex_to_reference.py)
REINDEX_REFERENCE_UNFIXED = {"3.30"}


def needs_reindex_reference(dials_version: str) -> bool:
    return ".".join(dials_version.split(".")[:2]) in REINDEX_REFERENCE_UNFIXED


def patch_reindex_reference() -> None:
    """dials.reindex against a reference: the comparison from dials/dials pull request 3355 (the
    Laue groups compared, not the space groups; both data sets merged in the asymmetric unit).
    Installed where it's looked up: dials.util.reindex binds it by name at import."""
    from dials.algorithms.symmetry import reindex_to_reference
    from dials.util import reindex

    from knobs.backends.dials.backports.reindex_to_reference import (
        determine_reindex_operator_against_reference,
    )

    reindex_to_reference.determine_reindex_operator_against_reference = (
        determine_reindex_operator_against_reference
    )
    reindex.determine_reindex_operator_against_reference = (
        determine_reindex_operator_against_reference
    )
