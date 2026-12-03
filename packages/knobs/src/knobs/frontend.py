"""knobs's configuration for the shared machinery (mxmod_control.frontend.FrontEnd): passed to the
controller and the tools by knobs's entry points."""

from __future__ import annotations

import shutil
import sys

from knobs import experiments
from knobs.backends import DATA_OUTPUTS, STEM_FILES
from knobs.renderers import IMAGES_KEY, RENDERERS
from knobs.schema import SCHEMA
from mxmod_control import env
from mxmod_control.frontend import FrontEnd


def env_sections() -> list[tuple[str, list[tuple[str, str]]]]:
    """`knobs env`'s backends: DIALS (in this Python, unimported) and mxi (on the PATH)."""
    from knobs.backends.dials import CHECKED_VERSIONS as DIALS_CHECKED
    from knobs.backends.mxi import CHECKED_VERSIONS as MXI_CHECKED
    from knobs.backends.mxi.runner import mxi_version

    dials = env.version("dials")
    dials_rows = [
        ("Version", dials or "not installed for this Python"),
        ("Status", env.checked(dials, DIALS_CHECKED, "knobs")),
    ]
    if dials:
        dials_rows.append(("Location", env.where("dials") or "?"))
        dials_rows += [
            (name, v)
            for name, v in (
                ("dxtbx", env.version("dxtbx")),
                ("cctbx-base", env.version("cctbx-base")),
            )
            if v
        ]
    path = shutil.which("mxi")
    mxi = mxi_version(path) if path else None
    mxi_rows = [
        ("Version", mxi or ("on the PATH, but said no version" if path else "not on the PATH")),
        ("Status", env.checked(mxi, MXI_CHECKED, "knobs")),
    ]
    if path:
        mxi_rows.append(("Location", path))
    return [("DIALS (the default backend)", dials_rows), ("mxi (--backend mxi)", mxi_rows)]


KNOBS = FrontEnd(
    name="knobs",
    distribution="mxmod-knobs",
    results_format="knobs-results/1",
    runner=(sys.executable, "-m", "knobs.runner"),
    schema=SCHEMA,
    renderers=RENDERERS,
    images_key=IMAGES_KEY,
    stem_files=STEM_FILES,
    data_outputs=DATA_OUTPUTS,
    # the environment variables that change what a backend does, recorded as set
    environment=(
        "DIALS_USE_MSGPACK", "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
        "PYTHONNOUSERSITE", "HDF5_PLUGIN_PATH", "HDF5_USE_FILE_LOCKING",
    ),
    env_sections=env_sections,
    experiments_at_end=experiments.at_end,
)  # fmt: skip
