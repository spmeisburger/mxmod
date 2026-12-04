# From DIALS (dials/dials pull request 3355), installed by patches.patch_reindex_reference into
# DIALS releases without it.
#
# Copyright (c) 2012 Diamond Light Source, Lawrence Berkeley National Laboratory, United Kingdom
# Research and Innovation, and contributors. All rights reserved.
#
# Redistribution and use in source and binary forms, with or without modification, are permitted
# provided that the following conditions are met:
#
# Redistributions of source code must retain the above copyright notice, this list of conditions
# and the following disclaimer.
#
# Redistributions in binary form must reproduce the above copyright notice, this list of conditions
# and the following disclaimer in the documentation and/or other materials provided with the
# distribution.
#
# Neither the name of the copyright holder nor the names of its contributors may be used to endorse
# or promote products derived from this software without specific prior written permission.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY EXPRESS OR
# IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND
# FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT OWNER OR
# CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
# DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
# DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER
# IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT
# OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

from __future__ import annotations

import copy
import logging

from cctbx import sgtbx
from mmtbx.scaling.twin_analyses import twin_laws

import dials.util
from dials.util import Sorry

# DIALS's own logger, so the output goes to dials.reindex.log as the original's does
logger = logging.getLogger("dials.algorithms.symmetry.reindex_to_reference")


def determine_reindex_operator_against_reference(test_miller_set, reference_miller_set):
    """Reindex a miller set to match a reference miller set.

    This function takes two miller arrays, a reference and a test array. The
    space group is checked to see if any reindexing may be required to give
    consistent indexing between both datasets. If possible twin operators exist,
    the different indexing options are tested against the reference set, using
    the correlation between datasets as the test. Both datasets are merged and
    compared in the asymmetric unit, so either may be merged or unmerged.


    Args:
      test_miller_set (cctbx.miller.array): The input miller set to be reindexed.
      reference_miller_set (cctbx.miller.array): The reference miller set.

    Returns:
      cctbx.sgtbx.change_of_basis_op: The change of basis operator which should be
      applied to the test dataset to give consistent indexing with the reference.
    """
    # The comparison of intensities only requires that both datasets share the
    # same Laue group (in the same setting), so that e.g. a reference in the
    # enantiomorphic space group can be used.
    if (
        reference_miller_set.space_group().build_derived_laue_group()
        != test_miller_set.space_group().build_derived_laue_group()
    ):
        raise Sorry(
            f"""The Laue groups of the input ({test_miller_set.space_group_info()}) and
reference ({reference_miller_set.space_group_info()}) datasets are not equal. Can only
reindex against a reference dataset if both datasets have the same Laue group."""
        )

    # Work around surprising behaviour of common_sets, as reported in
    # https://github.com/dials/dials/issues/2451
    if test_miller_set is reference_miller_set:
        test_miller_set = copy.deepcopy(reference_miller_set)

    twin_ops = twin_laws(miller_array=test_miller_set.eliminate_sys_absent()).operators
    twin_ops = [sgtbx.change_of_basis_op(op.operator.as_xyz()) for op in twin_ops]

    if twin_ops:
        logger.info(
            "Possible twin operators identified for space group %s:"
            % test_miller_set.space_group().info()
        )
        for op in twin_ops:
            logger.info(op)
    else:
        logger.info("No twin operators found")

    # Compare merged intensities in the asymmetric unit, as in dials.cosym, so
    # that every observation contributes and each candidate operator is scored
    # on the same set of unique reflections. Unmerged data keep their observed
    # indices, which would otherwise only match the reference if they happened
    # to lie in its asymmetric unit.
    test_merged = test_miller_set.as_non_anomalous_array().merge_equivalents().array()
    reference_merged = (
        reference_miller_set.as_non_anomalous_array().merge_equivalents().array()
    )

    # Always compare with the reference, even if there are no twin operators,
    # so that the agreement with the reference is reported, and a reference
    # with no reflections in common with the test dataset is caught.
    candidate_ops = [sgtbx.change_of_basis_op("a,b,c")] + twin_ops
    correlations = [
        test_merged.change_basis(op)
        .customized_copy(space_group_info=reference_merged.space_group_info())
        .map_to_asu()
        .correlation(reference_merged, assert_is_similar_symmetry=False)
        for op in candidate_ops
    ]
    if all(cc.n() == 0 for cc in correlations):
        raise Sorry(
            """The test and reference datasets have no reflections in common.
Check that the resolution ranges of the datasets overlap."""
        )

    # print out table of results and choose best
    header = ["Reindex op", "CC to reference", "N reflections"]
    rows = []
    for op, cc in zip(candidate_ops, correlations):
        label = "a, b, c (no reindex)" if op.is_identity_op() else str(op)
        rows.append([label, f"{cc.coefficient():.5f}", str(cc.n())])
    logger.info(dials.util.tabulate(rows, header))

    coefficients = [cc.coefficient() for cc in correlations]
    best_solution_idx = coefficients.index(max(coefficients))
    change_of_basis_op = candidate_ops[best_solution_idx]
    logger.info("\nOutcome of analysis against reference dataset:")
    if best_solution_idx == 0:
        logger.info("No reindexing required \n")
    else:
        logger.info(
            f"Reindexing required with the twin operator:{change_of_basis_op.as_hkl()}\n"
        )

    return change_of_basis_op
