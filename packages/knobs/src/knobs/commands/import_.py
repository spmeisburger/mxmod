from knobs.commands import Command, Signature
from mxmod_control.options import Numbers, Param

IMAGE_RANGE = Numbers(
    2, int, what="A,B (two image numbers)", name="range",
    check=lambda r: None if 1 <= r[0] <= r[1] else "expected 1 <= A <= B",
)  # fmt: skip


COMMAND = Command(
    name="import",
    summary="import images into an experiments file",
    signature=Signature.IMAGES,
    example="knobs import data/name_#####.cbf --image-range 1,720",
    params=(
        Param(
            "--image-range",
            "images A to B (counted from 1) of every sweep; required unless the files are listed or each input has its range",
            "A,B",
            IMAGE_RANGE,
        ),
    ),
    notes=(
        "IMAGES are templates (one run of #: name_#####.cbf), HDF5 masters (.h5, .hdf5, .nxs), or",
        "listed image files (their files define the range). Eiger data files (name_data_<digits>.h5),",
        "listed with their master, define the range instead of --image-range. Directories are refused.",
        "Several sweeps share one --image-range; or give each its range, as xia2's image=:",
        "name_master.h5:1:1800 (images 1 to 1800), name_master.h5:1:3600:900 (four sweeps of 900);",
        "one crystal's sweeps, each imported on its own, then combined into one imported.expt.",
    ),
)
