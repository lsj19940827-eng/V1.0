"""Public section-workbench quantities, ownership, query and saved input identity."""
from copy import deepcopy
import json

import numpy as np
import pytest

from 土石方计算.models.terrain import TINModel
from 土石方计算.services.network_alignment import build_ip_alignment
from 土石方计算.services.workbench_calculator import calculate_workbench, query_workbench_section


def case(layered=True):
    asset={"asset_id":"A","name":"分层暗涵","section_type":"rectangular_culvert",
        "station_start":0.,"station_end":10.,"enabled":True,
        "section":{"inner_width":2.,"inner_height":1.,"wall_thickness":.2,
                   "base_thickness":.2,"roof_thickness":.2},
        "profile_points":[{"station":0.,"elevation":6.},{"station":10.,"elevation":6.}],
        "construction":{"target_mode":"restore_terrain","installation_mode":"buried",
            "working_space_left":.5,"working_space_right":.5,"bedding_thickness":0.,"bedding_extension":0.,
            "excavation_slope_left":1.,"excavation_slope_right":1.}}
    if layered:
        asset["construction"].update(excavation_layer_mode="surface_thickness",overburden_thickness=2.,
            overburden_slope_left=1.5,overburden_slope_right=1.5,bedrock_slope_left=.5,bedrock_slope_right=.5)
    return {"schema_version":"1.0","alignment":build_ip_alignment([{"x":0.,"y":0.},{"x":10.,"y":0.}]),
            "assets":[asset]}


def terrain():
    return TINModel(np.array([[-50.,-50.,10.],[50.,-50.,10.],[50.,50.,10.],[-50.,50.,10.]]),
                    np.array([[0,1,2],[0,2,3]]))


def calculate(source):
    return calculate_workbench(terrain(),source,accuracy={"profile_step":5.,"max_refinements":1,
        "relative_tolerance":1e-7,"absolute_tolerance":1e-7})[1]


def test_hand_layer_volumes_and_query_use_same_interface_and_slopes():
    source=case()
    # 3.4m floor width; 2.2m rock rise followed by 2m cover rise.
    # Rock: (3.4*2.2+.5*2.2**2)*10. Cover: (5.6*2+1.5*2**2)*10.
    p=calculate(source)
    assert p["bedrock_volume"]==pytest.approx(99.)
    assert p["overburden_volume"]==pytest.approx(172.)
    assert p["excavation_volume"]==pytest.approx(271.)
    assert p["backfill_volume"]==pytest.approx(237.4)
    assert p["layered_excavation_scope"]["complete"] is True
    assert p["validation"]["sampling_mode"] == "fixed"
    assert p["validation"]["fixed_spacing_complete"] is True
    assert len(p["convergence_history"]) == 1
    assert p["validation"]["convergence_checked"] is False
    assert {s["station"] for s in p["sections"]} == {0., 5., 10.}
    for segment in p["segments"]:
        assert segment["excavation_volume"] == pytest.approx(
            segment["overburden_volume"] + segment["bedrock_volume"])
    record=query_workbench_section(terrain(),source,"A",5.)
    assert record["geology"]["thickness"]==2.
    assert all(z==pytest.approx(8.) for _,z in record["geology"]["interface_points"])
    assert record["roles"]["bedrock"]["area"]==pytest.approx(9.9)
    assert record["roles"]["overburden"]["area"]==pytest.approx(17.2)
    # A modern layered calculation does not require unused legacy single-slope values.
    for side in ("left","right"):source["assets"][0]["construction"].pop("excavation_slope_"+side)
    assert calculate(source)["excavation_volume"]==pytest.approx(271.)


def test_saved_snapshot_recalculates_and_thickness_change_invalidates_identity(tmp_path):
    p=calculate(case())
    path=tmp_path/"layered-result.json"
    path.write_text(json.dumps(p,ensure_ascii=False,allow_nan=False),encoding="utf8")
    saved=json.loads(path.read_text(encoding="utf8"))
    reopened=calculate(saved["inputs"]["workbench"])
    assert reopened["input_hash"]==p["input_hash"]
    assert reopened["sections"]==p["sections"]
    changed=deepcopy(saved["inputs"]["workbench"])
    changed["networks"][0]["assets"][0]["construction"]["overburden_thickness"]=1.
    assert calculate(changed)["input_hash"]!=p["input_hash"]


def test_partial_layer_scope_keeps_unclassified_quantities_explicit():
    source=case()
    source["assets"][0]["station_end"]=5.
    second=case(False)["assets"][0]
    second.update(asset_id="B",name="未设置分层的暗涵",station_start=5.)
    source["assets"].append(second)
    p=calculate(source)
    assert p["layered_excavation_scope"]["complete"] is False
    assert p["unclassified_excavation_volume"]>0
    assert p["excavation_volume"]==pytest.approx(p["overburden_volume"]+p["bedrock_volume"]+p["unclassified_excavation_volume"])
    assert all(s.get("geology") is None for s in p["sections"] if s["asset_id"]=="B")
    queried=query_workbench_section(terrain(),source,"B",7.5)
    assert queried["roles"]["unclassified_excavation"]["area"]==pytest.approx(queried["roles"]["excavation"]["area"])
    assert queried["roles"]["overburden"]["area"]==0.


def test_identical_overlapping_assets_each_retain_complete_layer_quantities():
    source=case()
    other=deepcopy(source["assets"][0]);other["asset_id"]="B"
    source["assets"].append(other)
    # Each actual cut is counted independently, including coincident objects.
    p=calculate_workbench(terrain(),source)[1]
    assert p["excavation_volume"]==pytest.approx(2*271.)
    assert p["overburden_volume"]==pytest.approx(2*172.)
    assert p["bedrock_volume"]==pytest.approx(2*99.)
    assert p["validation"]["overlap_policy"]=="independent_sections"
    assert p["excavation_volume"]==pytest.approx(p["overburden_volume"]+p["bedrock_volume"])
    assert all(r["excavation_volume"]==pytest.approx(271.) for r in p["assets"])
    for section in p["sections"]:
        areas=section["roles"]
        assert areas["excavation"]["area"]==pytest.approx(areas["overburden"]["area"]+areas["bedrock"]["area"])
        assert areas["overburden"]["weighted_area"]==pytest.approx(section["gross_weighted_areas"]["overburden"])


def test_unchanged_legacy_mode_keeps_quantities_and_ignores_inactive_drafts():
    source=case(False);p=calculate(source)
    source["assets"][0]["construction"].update(excavation_layer_mode="none",overburden_thickness=3.,
        overburden_slope_left=2.,overburden_slope_right=2.,bedrock_slope_left=0.,bedrock_slope_right=0.)
    q=calculate(source)
    assert q["quantities"]==p["quantities"]
    assert "overburden_volume" not in q


def test_deep_interface_is_visible_even_when_excavation_is_all_overburden():
    from 土石方计算.io.workbench_drawings import section_limits
    source=case();source["assets"][0]["construction"]["overburden_thickness"]=12.
    p=calculate(source)
    assert p["bedrock_volume"]==0.
    for section in p["sections"]:
        assert section_limits(section)[2]<=-2.


def test_unknown_layer_mode_cannot_silently_fall_back_to_single_slope():
    source=case();source["assets"][0]["construction"]["excavation_layer_mode"]="surface_thicknes"
    with pytest.raises(ValueError,match="未知开挖分层方式"):
        calculate(source)

