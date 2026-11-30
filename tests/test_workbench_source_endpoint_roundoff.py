"""Only true route endpoints may absorb micrometre source-chainage roundoff."""
from copy import deepcopy

import numpy as np
import pytest

from 土石方计算.adapters.workbench_sources import clip_plan_alignment, import_workbench_project
from 土石方计算.models.terrain import TINModel
from 土石方计算.services.batch_cover_profiles import prepare_batch_cover_profiles
from 土石方计算.services.construction_defaults import apply_assumed_construction
from 土石方计算.services.design_profiles import normalize_design_profile
from 土石方计算.services.network_alignment import build_ip_alignment
from 土石方计算.services.pipe_axis_continuity import (
    PipeAxisContinuityError, _plan_element, require_pipe_axis_continuity,
)


NATIVE_END = 9016.466598584093


def project(plan_end, *, source_end=NATIVE_END):
    plan = build_ip_alignment([{"x": 0., "y": 0.}, {"x": plan_end, "y": 0.}])
    return {"merged_panel": {"plan_elements": plan.elements, "calculated_nodes": [
        {"profile_row_id": "first", "structure_type": "有压管道", "name": "大佛乡",
         "station_MC": 0., "x": 0., "y": 0., "section_params": {"D": 1.3}},
        {"profile_row_id": "last", "structure_type": "有压管道", "name": "大佛乡",
         "station_MC": source_end, "x": plan_end, "y": 0., "section_params": {"D": 1.3}}]}}


@pytest.mark.parametrize("plan_end", [9016.466598584018, 9016.466595934618])
def test_sailong_native_tail_value_snaps_to_actual_plan_end_and_batch_cover_has_exact_coverage(plan_end):
    source = project(plan_end)
    original = deepcopy(source)
    inputs = import_workbench_project(source)
    assert source == original
    network, = inputs["networks"]
    asset, = network["assets"]
    assert asset["station_end"] == network["alignment"].end_station == plan_end
    assert asset["original_fields"]["records"][-1]["station_MC"] == NATIVE_END
    record, = inputs["station_boundary_adjustments"]
    assert record["original_station_m"] == NATIVE_END
    assert record["adopted_station_m"] == plan_end and record["tolerance_m"] == 1e-5
    assert record["difference_m"] == plan_end - NATIVE_END
    apply_assumed_construction(inputs, cover_depth=2.)
    terrain = TINModel(points=np.array([
        [-1., -20., 100.], [plan_end + 1., -20., 100.],
        [plan_end + 1., 20., 100.], [-1., 20., 100.]]),
        triangles=np.array([[0, 1, 2], [0, 2, 3]]))
    prepared, report = prepare_batch_cover_profiles(terrain, inputs, cover_depth=2., sample_step=20.)
    assert report["valid"] and report["completed_count"] == 1
    assert require_pipe_axis_continuity(prepared)["valid"]
    generated = prepared["networks"][0]["assets"][0]
    assert generated["design_profile"]["elements"][-1]["station_end"] == plan_end


def test_larger_source_overrun_is_still_rejected_instead_of_extrapolated():
    with pytest.raises(ValueError, match="越出真实路线"):
        import_workbench_project(project(9016.466595934618, source_end=9016.467595934618))


def test_an_interior_cut_close_to_the_end_is_not_moved_to_the_opposite_boundary():
    alignment = build_ip_alignment([{"x": 0., "y": 0.}, {"x": 100., "y": 0.}])
    clipped = clip_plan_alignment(alignment, 100. - 2e-6, 100.)
    assert clipped.start_station == 100. - 2e-6 and clipped.end_station == 100.
    with pytest.raises(ValueError, match="越出真实路线"):
        clip_plan_alignment(alignment, 0., 100. + 2e-5)


@pytest.mark.parametrize("epsilon", [7.457856554538012e-11, 5e-8])
def test_legacy_axis_entry_accepts_only_existing_plan_query_endpoint_roundoff(epsilon):
    inputs = import_workbench_project(project(10., source_end=10.))
    asset = inputs["networks"][0]["assets"][0]
    asset.update(station_start=-epsilon, station_end=10. + epsilon,
        design_profile=normalize_design_profile([
            {"station": -epsilon, "elevation": 97.}, {"station": 10. + epsilon, "elevation": 97.}],
            reference="pipe_axis"))
    report = require_pipe_axis_continuity(inputs)
    assert report["valid"]
    assert report["limits"][0]["station"] == 0.
    assert report["limits"][-1]["station"] == 10.


@pytest.mark.parametrize("epsilon", [2e-7, 2.65e-6])
def test_legacy_axis_entry_still_rejects_overrun_beyond_original_plan_query_tolerance(epsilon):
    inputs = import_workbench_project(project(10., source_end=10.))
    asset = inputs["networks"][0]["assets"][0]
    asset.update(station_end=10. + epsilon, design_profile=normalize_design_profile([
        {"station": 0., "elevation": 97.}, {"station": 10. + epsilon, "elevation": 97.}],
        reference="pipe_axis"))
    with pytest.raises(PipeAxisContinuityError, match="超出真实路线"):
        require_pipe_axis_continuity(inputs)


def test_plan_side_selection_at_an_interior_interface_remains_exact():
    alignment = build_ip_alignment([{"x": 0., "y": 0.}, {"x": 5., "y": 0., "turn_radius": 0.},
                                    {"x": 5., "y": 5.}])
    assert _plan_element(alignment, 5., "left") == alignment.elements[0]
    assert _plan_element(alignment, 5., "right") == alignment.elements[1]
    assert _plan_element(alignment, 5. - 5e-8, "right") == alignment.elements[0]
    assert _plan_element(alignment, 5. + 5e-8, "left") == alignment.elements[1]
