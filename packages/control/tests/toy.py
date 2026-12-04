"""A front end for control's tests, built on control alone: one command, `fake`, run by the fake
runner (fake_runner.py), whose programs are the `fake` backend's; its own record name and results
format, results schema and summary box, and file types: a stem names STEM.a and STEM.b."""

import sys
from pathlib import Path

from mxmod_control import digest, schema
from mxmod_control.frontend import FrontEnd

# cell, sigma_m, n_spots once; cell_refined, which a later result may refine
SCHEMA = {
    "fake": {
        schema.RESULTS: {
            "cell": schema.ONCE,
            "sigma_m": schema.ONCE,
            "n_spots": schema.ONCE,
            "cell_refined": schema.REFINED,
        }
    }
}


def _fake(summary):
    r = summary["results"]
    lines = []
    if "n_spots" in r:
        lines.append(digest.kv("Spots", digest.v(r["n_spots"])))
    if "sigma_m" in r:
        lines.append(digest.kv("Sigma m", digest.v(r["sigma_m"][-1]), mark=r["sigma_m"][-1] > 1))
    return lines


TOY = FrontEnd(
    name="toy",
    distribution="toy",  # not installed: its version is "?"
    results_format="toy-results/1",
    runner=(sys.executable, str(Path(__file__).with_name("fake_runner.py"))),
    schema=SCHEMA,
    renderers={"fake": _fake},
    images_key=frozenset({"fake"}),
    stem_files=(".a", ".b"),
    data_outputs=("made.a", "made.b"),
    environment=("TOY_SETTING",),
    env_sections=lambda: [("fake (the backend)", [("Version", "1.0")])],
)
