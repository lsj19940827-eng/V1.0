from copy import deepcopy
import math

import numpy as np
import pytest

from 土石方计算.adapters.workbench_sources import import_workbench_project
from 土石方计算.models.terrain import TINModel
from 土石方计算.services.construction_defaults import apply_assumed_construction
from 土石方计算.services.dedicated_structure_geometry import dedicated_structure, tunnel_void
from 土石方计算.services.network_alignment import NetworkAlignment
from 土石方计算.services.workbench_calculator import calculate_workbench


def terrain(z):
    return TINModel(np.array([[-1.,-20.,z],[11.,-20.,z],[11.,20.,z],[-1.,20.,z]]),
                    np.array([[0,1,2],[0,2,3]]))


def inputs(typ, section, z=0., kind="tunnel"):
    asset={"asset_id":"dedicated", "name":"专用断面", "kind":kind,"section_type":typ,
           "station_start":0.,"station_end":10.,"section":section,
           "profile_points":[{"station":0.,"elevation":z},{"station":10.,"elevation":z}],
           "construction":{"excavation_clearance":.1,"working_space_left":0.,"working_space_right":0.,
              "bedding_thickness":0.,"bedding_extension":0.,"target_mode":"restore_terrain",
              "excavation_slope_left":0.,"excavation_slope_right":0.,"excavation_slope_front":0.,"excavation_slope_back":0.,
              "working_space_front":0.,"working_space_back":0.}}
    line=NetworkAlignment([{"kind":"line","station_start":0.,"station_end":10.,"length":10.,
        "start_xy":[0.,0.],"end_xy":[10.,0.],"tangent_angle":0.}],[])
    return {"networks":[{"network_id":"n","alignment":line,"assets":[asset]}]}


def test_circle_tunnel_counts_closed_excavation_lining_shotcrete_and_overbreak():
    data=inputs("circular_tunnel",{"inner_diameter":3.,"lining_thickness":.3,"shotcrete_thickness":.1})
    result,payload=calculate_workbench(terrain(10.),data,accuracy={"arc_segments":256})
    assert payload["excavation_volume"]==pytest.approx(math.pi*2.**2*10,rel=.001)
    assert payload["concrete_volume"]==pytest.approx(math.pi*(1.8**2-1.5**2)*10,rel=.001)
    shot=next(x for x in payload["quantity_items"] if x["component_id"]=="tunnel_shotcrete")
    assert shot["quantity"]==pytest.approx(math.pi*(1.9**2-1.8**2)*10,rel=.001)
    assert payload["backfill_volume"]==pytest.approx(math.pi*(2.**2-1.9**2)*10,rel=.001)
    assert payload["all_concrete_volume"]==pytest.approx(payload["concrete_volume"]+shot["quantity"])
    assert payload["quantity_scope_complete"] is False


def test_sloping_tunnel_buffers_in_normal_plane_then_integrates_true_length():
    data=inputs("circular_tunnel",{"inner_diameter":3.,"lining_thickness":.3,"shotcrete_thickness":.1})
    data["networks"][0]["assets"][0]["profile_points"][1]["elevation"]=10.
    _,payload=calculate_workbench(terrain(20.),data,accuracy={"arc_segments":256})
    length=10*math.sqrt(2)
    assert payload["excavation_volume"]==pytest.approx(math.pi*2.**2*length,rel=.001)
    assert payload["concrete_volume"]==pytest.approx(math.pi*(1.8**2-1.5**2)*length,rel=.001)
    shot=next(x for x in payload["quantity_items"] if x["component_id"]=="tunnel_shotcrete")
    assert shot["quantity"]==pytest.approx(math.pi*(1.9**2-1.8**2)*length,rel=.001)
    assert payload["backfill_volume"]==pytest.approx(math.pi*(2.**2-1.9**2)*length,rel=.001)


@pytest.mark.parametrize("typ,section",[
    ("arch_tunnel",{"inner_width":3.,"inner_height":3.,"wall_height":1.5,"arch_angle_degrees":180.}),
    ("flat_bottom_tunnel",{"inner_diameter":3.,"bottom_width":1.5}),
    ("horseshoe_tunnel",{"inner_radius":1.5,"horseshoe_type":1}),
    ("horseshoe_tunnel",{"inner_radius":1.5,"horseshoe_type":2}),
])
def test_each_hydraulic_tunnel_shape_stays_native_and_closed(typ,section):
    asset={"section_type":typ,"section":{**section,"lining_thickness":.3,"shotcrete_thickness":0.}}
    shape=dedicated_structure(asset,arc_segments=256)
    assert shape["outer"].is_valid and shape["net_void"].is_valid
    assert shape["net_void"].bounds[1]==pytest.approx(0.,abs=1e-10)
    assert shape["materials"]["concrete"].area>0


def test_aqueduct_discrete_boundaries_are_integrated_and_foundation_is_excavated():
    members=[{"component_id":"footing","name":"基础","material":"concrete","grade":"C25",
          "station_start":4.,"station_end":6.,"offset":0.,"width":4.,"bottom_elevation":0.,"top_elevation":1.,"excavate":True},
        {"component_id":"pier","name":"墩身","material":"concrete","grade":"C25",
          "station_start":4.5,"station_end":5.5,"offset":0.,"width":1.,"bottom_elevation":1.,"top_elevation":9.8,"excavate":False}]
    data=inputs("aqueduct_rectangular",{"inner_width":2.,"inner_height":2.,"base_thickness":.2,
         "wall_thickness_left":.2,"wall_thickness_right":.2,"discrete_components":members},z=10.,kind="aqueduct")
    _,payload=calculate_workbench(terrain(2.),data)
    by_id={r["component_id"]:r for r in payload["quantity_items"]}
    footing=next(r for r in payload["quantity_items"] if r.get("parent_component_id")=="footing" and r["component_id"]=="concrete")
    assert footing["quantity"]==pytest.approx(8.)
    assert by_id["pier"]["quantity"]==pytest.approx(8.8)
    # Independent sections retain the pier's own 1 m3 below-ground cut,
    # even where it lies inside the separately cut foundation pit.
    assert payload["excavation_volume"]==pytest.approx(17.)
    assert payload["backfill_volume"]==pytest.approx(8.)
    assert payload["all_concrete_volume"]==pytest.approx(payload["concrete_volume"]+8.8)


@pytest.mark.parametrize("shape", ["aqueduct_u", "aqueduct_rectangular"])
def test_embedded_aqueduct_body_opens_the_shore_and_clears_the_flow_section(shape):
    section = {"inner_radius": 1., "inner_width": 2., "inner_height": 1.5,
               "base_thickness": .25, "wall_thickness_left": .25, "wall_thickness_right": .25}
    source = inputs(shape, section, kind="aqueduct")
    source["networks"][0]["assets"][0]["construction"]["excavation_clearance"] = 0.
    def measure(ground):
        return calculate_workbench(terrain(ground), source, accuracy={"arc_segments": 256})[1]

    assert measure(-1.)["excavation_volume"] == 0.
    shallow = measure(0.)
    radius = 1.25
    # At the inside invert only the bottom circular segment penetrates the bank.
    wet_area = radius**2*math.acos(1./radius) - math.sqrt(radius**2 - 1.)
    expected = wet_area if shape == "aqueduct_u" else 2.5 * .25
    assert shallow["excavation_volume"] == pytest.approx(expected * 10., rel=.001)
    assert shallow["backfill_volume"] == pytest.approx(0., abs=1.e-8)

    buried = measure(2.)
    deep_area = math.pi * radius**2 / 2 + 2.5 if shape == "aqueduct_u" else 2.5 * 2.25
    assert buried["excavation_volume"] == pytest.approx(deep_area * 10., rel=.001)
    assert buried["backfill_volume"] == pytest.approx(0., abs=1.e-8)


def test_foundation_four_sided_pit_uses_fixed_endpoint_areas_without_duplicate_material():
    footing={"component_id":"footing","name":"基础","material":"concrete","grade":"C25",
        "station_start":4.,"station_end":6.,"offset":0.,"width":4.,
        "bottom_elevation":0.,"top_elevation":1.,"excavate":True}
    data=inputs("aqueduct_rectangular",{"inner_width":2.,"inner_height":2.,"base_thickness":.2,
        "wall_thickness_left":.2,"wall_thickness_right":.2,"discrete_components":[footing]},z=10.,kind="aqueduct")
    data["networks"][0]["assets"][0]["construction"].update({"excavation_slope_"+side:1.
        for side in ("left","right","front","back")})
    _,payload=calculate_workbench(terrain(2.),data)
    # Fixed cuts at local -3,-1,0,1,3 have areas 0,12,12,12,0.
    # The authorized workbench rule averages adjacent areas, without Simpson
    # midpoints or adaptive refinement.
    expected=2*(0+12)/2+1*12+1*12+2*(12+0)/2
    assert payload["excavation_volume"]==pytest.approx(expected,abs=1e-8)
    assert payload["backfill_volume"]==pytest.approx(expected-8.,abs=1e-8)
    rows=[r for r in payload["assets"] if r.get("generated_aqueduct_foundation")]
    assert len(rows)==1 and rows[0]["concrete_volume"]==pytest.approx(8.)
    assert rows[0]["parent_component_id"]=="footing"
    assert rows[0]["station_start"] < -1. and rows[0]["station_end"] > 1.


def test_all_water_profile_types_import_clear_dimensions_without_figure_dimensions():
    types=["渡槽-U形","渡槽-矩形","隧洞-圆形","隧洞-平底圆形","隧洞-圆拱直墙型","隧洞-马蹄形Ⅰ型","隧洞-马蹄形Ⅱ型"]
    for rawtype in types:
        nodes=[{"profile_row_id":str(s),"structure_type":rawtype,"name":"A","x":s,"y":0.,"station_MC":s,
                "bottom_elevation":100.,"top_elevation":103.,"structure_height":3.,
                "section_params":{"B":2.,"D":3.,"R":1.5,"theta_deg":180.}} for s in (0.,10.)]
        source={"water_profile_panel":{"calculated_nodes":nodes}}
        original=deepcopy(source)
        imported=import_workbench_project(source)
        assert source==original
        assert not imported["excluded"]
        asset=imported["networks"][0]["assets"][0]
        assert asset["profile_points"][0]["elevation"]==100.
        assert asset["section"]["inner_height"]==3.
        apply_assumed_construction(imported)
        assert asset["section"]["inner_height"]==3.
        if asset["kind"]=="tunnel":
            assert asset["section"]["lining_thickness"] == .3
            assert asset["section"]["shotcrete_thickness"] == 0.
            assert asset["construction"]["excavation_clearance"] == 0.
            assert "section.lining_thickness" not in asset["missing_fields"]
            assert "outer_diameter" not in asset["section"]
