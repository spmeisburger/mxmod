# Local test data

The data tests use mac1 data that isn't in the repository: SARS-CoV-2 Mac1 crystals from the SBGrid
Data Bank (entries 1301, CHESS 2025-09-24, and 1303, ALS 2025-10-15) and the model 7KQO from the
PDB. Link it here on each machine (this directory is gitignored apart from this file), or set the
environment variables instead. Tests whose data is missing are skipped.

`../fetch_testdata.sh DIR` fetches what the tests read (about 3 GB, by rsync) and says which
variables to set; CI runs it.

| Link | Contents | Variable |
|---|---|---|
| `mac1_cbf/` | ALS mac1 CBF images, `mac1_12_1_#####.cbf`, images 1–50 | `KNOBS_TEST_MAC1_CBF` (the directory) |
| `mac1_h5/` | CHESS Eiger HDF5: a `*_master.h5` with at least its first data file (images 1–100) | `KNOBS_TEST_MAC1_H5` (the master file) |
| `mac1_crystals/` | CHESS crystals `mac1_2`, `mac1_3` and `mac1_5`, a directory each holding a master and at least its first two data files (images 1–200) | `KNOBS_TEST_MAC1_CRYSTALS` (the directory) |
| `7kqo.pdb` | the mac1 model 7KQO (P43), from the PDB | `KNOBS_TEST_MAC1_PDB` |

**The HDF5 data are read by DIALS's own format class** (DIALS 3.30), the rotation axis given at
import (`geometry.goniometer.axis=-1,0,0`). DIALS and mxi open every data file a master links to,
so the tests read a copy of the master that links only the data files present (the `mac1_h5`
fixture): the rest of the data set needn't be fetched.

A CHESS format class still installed (`dials-extensions`, or `dxtbx_custom` in the user site) takes
precedence over DIALS's own; the test of DIALS's own skips, saying so. Uninstall it, or run the
tests with `PYTHONNOUSERSITE=1` if it's in the user site.

```bash
ln -s /path/to/als_20251015/mac1_12/crystal packages/knobs/tests/data/mac1_cbf
ln -s /path/to/chess_20250924/mac1_5/crystal packages/knobs/tests/data/mac1_h5
ln -s /path/to/7kqo.pdb packages/knobs/tests/data/7kqo.pdb
```
