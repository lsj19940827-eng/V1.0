"""Dashboard decisions survive save/reopen and drive the same queried geometry."""
from copy import deepcopy

import pytest

from test_dedicated_structure_quantities import inputs, terrain
from 土石方计算.services.default_section_schemes import default_section_scheme
from 土石方计算.services.section_scheme_bindings import apply_section_scheme
from 土石方计算.services.workbench_calculator import calculate_workbench, query_workbench_section


def pipe_inputs():
    data=inputs("circular_siphon",{"inner_diameter":1.,"wall_thickness":.1,"material":"concrete"},z=0.,kind="siphon")
    data["networks"][0]["assets"][0]["construction"]["installation_mode"]="buried"
    return data


def test_root_station_lookup_uses_correct_scheme_on_each_side_of_boundary():
    data=pipe_inputs()
    scheme = default_section_scheme(data["networks"][0]["assets"][0])
    for start,end,t in [(0,4,.1),(4,6,.3),(6,10,.1)]:
        data=apply_section_scheme(data,route_id="n",asset_id="dedicated",station_start=start,station_end=end,
            scheme=scheme, overrides={"construction.pipe_seat.enabled": False, "construction.bedding_thickness": t})
    left=query_workbench_section(terrain(3.),data,"dedicated",4.,"left")
    right=query_workbench_section(terrain(3.),data,"dedicated",4.,"right")
    assert right["roles"]["bedding"]["area"]==pytest.approx(3*left["roles"]["bedding"]["area"])
    assert left["asset_id"]!=right["asset_id"]


def test_one_section_preview_is_not_blocked_by_another_unfinished_asset():
    data=pipe_inputs()
    other=deepcopy(data["networks"][0]["assets"][0]);other["asset_id"]="unfinished"
    other["construction"]={};other["station_start"]=0.;other["station_end"]=10.
    data["networks"][0]["assets"].append(other)
    result=query_workbench_section(terrain(3.),data,"dedicated",5.)
    assert result["view_only"] and result["roles"]["concrete"]["area"]>0
    with pytest.raises(ValueError):calculate_workbench(terrain(3.),data)


def test_explicit_local_anchor_counts_actual_body_minus_pipe_opening():
    data=pipe_inputs()
    body={"component_id":"anchor","name":"局部镇墩","material":"concrete","grade":"C20",
        "station_start":4.,"station_end":6.,"width":3.,"bottom_elevation":-2.,"top_elevation":2.,"pipe_opening":True}
    asset = data["networks"][0]["assets"][0]
    data=apply_section_scheme(data,route_id="n",asset_id="dedicated",station_start=4,station_end=6,
        scheme=default_section_scheme(asset), overrides={"section.discrete_components": [body],
            "construction.pipe_seat.enabled": False, "construction.bedding_thickness": 0.})
    _,payload=calculate_workbench(terrain(3.),data,accuracy={"profile_step":10.,"arc_segments":256})
    anchor=next(item for item in payload["quantity_items"] if item["component_id"]=="anchor")
    import math
    assert anchor["quantity"]==pytest.approx((12-math.pi*.6**2)*2,rel=.0001)
    assert (anchor["station_start"],anchor["station_end"])==(4,6)
