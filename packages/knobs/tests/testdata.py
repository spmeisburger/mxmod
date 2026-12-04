"""The local test data: where it is, and whether DIALS is here to read it."""

import importlib.util
import os
from pathlib import Path

HAVE_DIALS = importlib.util.find_spec("dials") is not None

# Local test data, skipped when absent. Each machine links it into
# data/ beside this file (gitignored; see data/README.md), or points the environment variables at it.
DATA = Path(__file__).parent / "data"


def _master(directory: Path) -> Path:
    masters = sorted(directory.glob("*_master.h5")) if directory.is_dir() else []
    return masters[0] if masters else directory / "missing_master.h5"


# mac1 ALS CBF images (mac1_12_1_#####.cbf, at least 1–20)
MAC1_CBF = Path(os.environ.get("KNOBS_TEST_MAC1_CBF", DATA / "mac1_cbf"))
# CHESS Eiger HDF5: a master with (at least) its first data file, images 1–100
MAC1_H5 = Path(os.environ.get("KNOBS_TEST_MAC1_H5", _master(DATA / "mac1_h5")))
# CHESS crystals mac1_2, mac1_3 and mac1_5 (SBGrid 1301), each in a directory of its own with a
# master and (at least) its first two data files, images 1–200
MAC1_CRYSTALS = Path(os.environ.get("KNOBS_TEST_MAC1_CRYSTALS", DATA / "mac1_crystals"))
# a mac1 model in P43 (PDB 7KQO), the reference for reindexing
MAC1_PDB = Path(os.environ.get("KNOBS_TEST_MAC1_PDB", DATA / "7kqo.pdb"))
