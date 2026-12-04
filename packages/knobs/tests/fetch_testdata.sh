#!/usr/bin/env bash
# Fetch the data tests' mac1 data from SBGrid (rsync) into DIR, laid out as SBGrid has it, and the
# mac1 model from the PDB. About 3 GB; files already there are kept. Then it prints the variables
# that point the tests at it.
#
#   bash packages/knobs/tests/fetch_testdata.sh DIR
set -euo pipefail
DIR=${1:?usage: fetch_testdata.sh DIR}
SBGRID=rsync://data.sbgrid.org/10.15785/SBGRID

fetch() {  # fetch ENTRY SUBDIRECTORY RSYNC-FILTERS...
    local entry=$1 sub=$2
    shift 2
    mkdir -p "$DIR/$entry/$sub"
    rsync -rt --contimeout=60 "$@" --exclude='*' "$SBGRID/$entry/$sub/" "$DIR/$entry/$sub/"
}

# CHESS 2025-09-24 (SBGrid 1301): three crystals, each its master and first two data files (images
# 1–200); mac1_2's files are named mac1_3_50
for crystal in mac1_2:mac1_3_50 mac1_3:mac1_3_54 mac1_5:mac1_5_61; do
    stem=${crystal#*:}
    fetch 1301 "${crystal%%:*}/crystal" --include="${stem}_master.h5" --include="${stem}_data_00000[12].h5"
done
# ALS 2025-10-15 (SBGrid 1303): mac1_12 images 1–50
fetch 1303 mac1_12/crystal --include='mac1_12_1_000[0-4][0-9].cbf' --include='mac1_12_1_00050.cbf'
# the mac1 model in P43 (PDB 7KQO)
[[ -s $DIR/7kqo.pdb ]] || curl -fsSL -o "$DIR/7kqo.pdb" https://files.rcsb.org/download/7KQO.pdb
DIR=$(cd "$DIR" && pwd)
cat <<END
export KNOBS_TEST_MAC1_CRYSTALS=$DIR/1301
export KNOBS_TEST_MAC1_H5=$DIR/1301/mac1_5/crystal/mac1_5_61_master.h5
export KNOBS_TEST_MAC1_CBF=$DIR/1303/mac1_12/crystal
export KNOBS_TEST_MAC1_PDB=$DIR/7kqo.pdb
END
