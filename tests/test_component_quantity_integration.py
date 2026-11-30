"""Independent section, surface and multi-unit integration anchors."""
from copy import deepcopy
import math

import numpy as np
import pytest
from shapely.geometry import LineString

from 土石方计算.models.terrain import TINModel
from 土石方计算.services.component_quantities import surface_rate
from 土石方计算.services.network_alignment import build_ip_alignment
from 土石方计算.services.workbench_calculator import calculate_workbench


def inputs(section, kind="rectangular_culvert", length=10.):
    return {"networks":[{"network_id":"parameterized", "name":"独立几何参照",
        "alignment":build_ip_alignment([{"x":0.,"y":0.},{"x":length,"y":0.}]),
        "assets":[{"asset_id":"a", "name":"参数化构造", "kind":"culvert" if "culvert" in kind else "open_channel",
          "section_type":kind,"station_start":0.,"station_end":length,"section":section,
          "profile_points":[{"station":0.,"elevation":8.},{"station":length,"elevation":8.}],
          "construction":{"target_mode":"restore_terrain" if "culvert" in kind else "union_terrain",
              "working_space_left":.5,"working_space_right":.5,"bedding_thickness":.1,
              "bedding_extension":.3,"excavation_slope_left":0.,"excavation_slope_right":0.,
              "bank_top_width_left":.5,"bank_top_width_right":.5,"bank_slope_left":1.5,"bank_slope_right":1.5}}]}],
            "pits":[],"excluded":[],"diagnostics":[]}


def calculate(source):
    ground=TINModel(np.array([[-100.,-100.,12.],[100.,-100.,12.],[100.,100.,12.],[-100.,100.,12.]]),np.array([[0,1,2],[0,2,3]]))
    return calculate_workbench(ground,source,accuracy={"profile_step":5.,"max_refinements":1,
        "relative_tolerance":1e-6,"absolute_tolerance":1e-7,"arc_segments":512})[1]


@pytest.mark.parametrize("height",[2.,2.5])
def test_parameterized_chamfer_material_quantity_uses_actual_height(height):
    section={"inner_width":2.2,"inner_height":height,"wall_thickness_left":.3,"wall_thickness_right":.3,
             "base_thickness":.3,"roof_thickness":.3,"inner_chamfers":.3,"material_grade":"C25F100W4",
             "material_specs":{"bedding":{"name":"C15找平","material":"concrete","grade":"C15"}}}
    source=inputs(section);frozen=deepcopy(source);p=calculate(source)
    expected=(2.8*(height+.6)-2.2*height+4*.3*.3/2)*10
    assert p["concrete_volume"]==pytest.approx(expected)
    assert p["bedding_volume"]==pytest.approx(3.4*.1*10)
    items={r["component_id"]:r for r in p["quantity_items"]}
    assert items["concrete"]["quantity"]==pytest.approx(expected)
    assert items["bedding"]["grade"]=="C15"
    assert source["networks"][0]["assets"]==frozen["networks"][0]["assets"]
    assert source["networks"][0]["alignment"].to_dict()==frozen["networks"][0]["alignment"].to_dict()


def test_open_u_mortar_and_membrane_are_separate_actual_units_and_occupancy():
    r=.5;h=1.151;t=.08;delta=.02;half=math.radians(76);alpha=math.radians(14)
    section={"inner_radius":r,"inner_height":h,"u_arc_angle_degrees":152.,"u_side_angle_degrees":14.,
             "wall_thickness_left":t,"wall_thickness_right":t,"base_thickness":t,
             "component_specs":[{"component_id":"mortar","name":"砂浆找平","material":"mortar","grade":"M10",
                                 "unit":"m3","geometry_kind":"outer_offset_layer","thickness_m":delta},
                                {"component_id":"membrane","name":"复合土工膜","material":"membrane","unit":"m2",
                                 "geometry_kind":"outer_surface","offset_m":0.,"thickness_m":.0005}]}
    source=inputs(section,"u_channel");p=calculate(source)
    q=r+t
    outer_length=q*2*half+2*(h-r+q*math.cos(half))/math.cos(alpha)
    mortar_area=outer_length*delta+(half+math.tan(alpha))*delta*delta
    items={row["component_id"]:row for row in p["quantity_items"]}
    assert items["mortar"]["quantity"]==pytest.approx(mortar_area*10,rel=2e-5)
    assert items["membrane"]["quantity"]==pytest.approx(outer_length*10,rel=2e-5)
    assert items["mortar"]["unit"]=="m3" and items["membrane"]["unit"]=="m2"
    assert p["bedding_volume"]==0
    assert p["quantity_items"] and all(s["quantity_items"] for s in p["segments"])
    assert all(s["structure_geometry"]["net_void"] for s in p["sections"])
    # The mortar expands the crown platform by delta/cos(alpha) each side.
    # The excavation therefore also includes both widened above-crown strips.
    section_without=deepcopy(section);section_without["component_specs"]=[]
    baseline=calculate(inputs(section_without,"u_channel"))
    above_crown_strips=2*delta/math.cos(alpha)*(12-(8+h))*10
    assert ((p["excavation_volume"]-baseline["excavation_volume"])
            -(p["backfill_volume"]-baseline["backfill_volume"]))==pytest.approx(mortar_area*10+above_crown_strips,rel=2e-5)


def test_surface_orientation_accounts_for_actual_grade_and_curvature():
    assert surface_rate(LineString([(0,0),(0,2)]),0.,.75)==pytest.approx(2.)
    assert surface_rate(LineString([(-1,0),(1,0)]),0.,.75)==pytest.approx(2*1.25)
    assert surface_rate(LineString([(2,0),(2,3)]),.1,0.)==pytest.approx(3*1.2)
