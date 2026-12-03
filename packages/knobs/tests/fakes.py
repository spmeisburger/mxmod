"""knobs under a fake runner, for tests of knobs's side of a job (the command line, the experiments
read at the end, the summary boxes): knobs's configuration, but control's fake runner
(packages/control/tests/fake_runner.py) and a fake command's results schema: cell, sigma_m, n_spots;
cell_refined, which a later result may refine."""

import dataclasses
import sys
from pathlib import Path

from knobs.frontend import KNOBS
from mxmod_control import schema

FAKE_SCHEMA = {
    schema.RESULTS: {
        "cell": schema.ONCE,
        "sigma_m": schema.ONCE,
        "n_spots": schema.ONCE,
        "cell_refined": schema.REFINED,
    }
}

FAKE = dataclasses.replace(
    KNOBS,
    runner=(
        sys.executable,
        str(Path(__file__).parents[2] / "control" / "tests" / "fake_runner.py"),
    ),
    schema={**KNOBS.schema, "fake": FAKE_SCHEMA},
)
