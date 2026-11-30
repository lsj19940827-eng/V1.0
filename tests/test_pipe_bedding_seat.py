"""A 120-degree cradle is measured as bedding, including above pipe bottom."""
import math

import pytest

from 土石方计算.services.section_geometry import (
    add_foundation_materials, section_structure, construction_on_ground,
)


@pytest.mark.parametrize("diameter,slope", [(.9, 0.), (.6, 0.), (.9, .4)])
def test_bedding_cradle_uses_full_120_degree_region_once(diameter, slope):
    asset = {"kind": "pipe", "section_type": "circular_culvert",
        "section": {"earthwork_envelope_only": True, "outer_diameter": diameter},
        "design_profile": {"reference": "pipe_axis"}}
    structure = section_structure(asset, elevation=100., slope=slope, arc_segments=4096)
    radius = diameter / 2
    vertical_radius = radius * math.hypot(1., slope)
    width = diameter + .2
    seat = {"material_role": "bedding", "support_angle": 120.,
        "base_thickness": .2, "bottom_width": width}
    result = add_foundation_materials(structure, {"bedding_thickness": .2,
        "bedding_extension": .1, "pipe_seat": seat})
    angle = math.radians(120.)
    expected = width * (.2 + vertical_radius / 2) - radius * vertical_radius * (angle - math.sin(angle)) / 2
    bedding = result["materials"]["bedding"]
    assert bedding.area == pytest.approx(expected, abs=2e-7)
    assert bedding.bounds[1] == pytest.approx(100. - vertical_radius - .2)
    assert bedding.bounds[3] == pytest.approx(100. - vertical_radius / 2)
    assert bedding.intersection(result["outer"]).area == pytest.approx(0., abs=1e-10)
    assert result["materials"]["concrete"].is_empty
    assert result["measured"].equals(bedding)
    assert result["occupancy"].area == pytest.approx(result["outer"].area + bedding.area)


def test_unmarked_seat_retains_original_concrete_material():
    asset = {"kind": "pipe", "section_type": "circular_culvert",
        "section": {"inner_diameter": .84, "wall_thickness": .03, "material": "steel"},
        "design_profile": {"reference": "pipe_axis"}}
    structure = section_structure(asset, elevation=100.)
    result = add_foundation_materials(structure, {"bedding_thickness": 0.,
        "pipe_seat": {"support_angle": 120., "base_thickness": .2, "bottom_width": 1.1}})
    assert result["materials"]["concrete"].area > 0.
    assert result["materials"]["bedding"].is_empty


@pytest.mark.parametrize("diameter", [.9, .6])
def test_support_angle_and_base_depth_define_closed_cradle_without_extra_width(diameter):
    asset = {"kind": "pipe", "section_type": "circular_culvert",
        "section": {"earthwork_envelope_only": True, "outer_diameter": diameter},
        "design_profile": {"reference": "pipe_axis"}}
    structure = section_structure(asset, elevation=100., arc_segments=4096)
    seat = {"material_role": "bedding", "support_angle": 120.,
        "base_thickness": .2, "bottom_width_mode": "support_chord"}
    result = add_foundation_materials(structure, {"bedding_thickness": 0., "pipe_seat": seat})
    theta = math.radians(120.)
    radius = diameter/2
    width = diameter*math.sin(theta/2)
    expected = width*(.2+radius/2)-radius**2*(theta-math.sin(theta))/2
    assert result["materials"]["bedding"].area == pytest.approx(expected, abs=2e-7)
    assert result["measured"].bounds == pytest.approx((-width/2,100.-radius-.2,width/2,100.-radius/2))


@pytest.mark.parametrize("diameter,slope,left_space,right_space",[(.9,0.,.8,.8),(.6,0.,.8,.8),(.9,.4,.5,1.1)])
def test_vertical_trench_bottom_compatibility_keeps_previous_rectangle(diameter,slope,left_space,right_space):
    asset={"kind":"pipe","section_type":"circular_culvert","section":{"earthwork_envelope_only":True,"outer_diameter":diameter},
           "design_profile":{"reference":"pipe_axis"}}
    radius=diameter/2;vertical_radius=radius*math.hypot(1.,slope)
    seat={"enabled":True,"material_role":"bedding","bottom_width_mode":"trench_bottom","side_boundary_mode":"vertical","support_angle":120.,
          "base_thickness":.2,"bottom_width":.1,"extension":10.,"height":1.}
    construction={"bedding_thickness":0.,"working_space_left":left_space,"working_space_right":right_space,
        "excavation_slope_left":1.,"excavation_slope_right":1.,"target_mode":"restore_terrain","pipe_seat":seat}
    asset["construction"]=construction
    result=add_foundation_materials(section_structure(asset,elevation=100.,slope=slope,arc_segments=4096),construction)
    bedding=result["materials"]["bedding"]
    floor=100.-vertical_radius-.2;top=100.-vertical_radius/2
    left=-radius-left_space;right=radius+right_space;width=right-left
    circular_segment=radius*vertical_radius*(2*math.pi/3-math.sin(2*math.pi/3))/2
    assert bedding.bounds==pytest.approx((left,floor,right,top))
    assert bedding.area==pytest.approx(width*(.2+vertical_radius/2)-circular_segment,abs=2e-7)
    assert bedding.intersection(result["outer"]).area==pytest.approx(0.,abs=1e-10)
    assert result["materials"]["concrete"].is_empty
    # New mode itself defines outside-wall workspace, including when a legacy
    # input has no working_space_reference. Never expand its base a second time.
    state=construction_on_ground(asset,result,[(-20.,103.),(20.,103.)],bottom=90.,top=110.)
    assert state["floor_path"]==pytest.approx([(left,floor),(right,floor)])


def test_full_workspace_bedding_terrain_query_starts_from_actual_trench_floor_not_expanded_base(monkeypatch):
    import numpy as np
    from 土石方计算.core.tin_interpolator import TINInterpolator
    from 土石方计算.models.terrain import TINModel
    from 土石方计算.services.network_alignment import build_ip_alignment
    from 土石方计算.services.network_section_calculator import calculate_network_sections
    original=TINInterpolator.section_line;queries=[]
    def record(self,center,normal,start,end,*args,**kwargs):
        queries.append((start,end))
        return original(self,center,normal,start,end,*args,**kwargs)
    monkeypatch.setattr(TINInterpolator,"section_line",record)
    tin=TINModel(np.array([[-10.,-2.6,10.],[20.,-2.6,10.],[20.,2.6,10.],[-10.,2.6,10.]]),np.array([[0,1,2],[0,2,3]]))
    asset={"asset_id":"full-base","kind":"pipe","section_type":"circular_culvert","workbench_geometry":True,
        "section":{"earthwork_envelope_only":True,"outer_diameter":.9},"station_start":0.,"station_end":10.,
        "design_profile":{"reference":"pipe_axis","elements":[{"kind":"line","station_start":0.,"station_end":10.,"z_start":9.5,"slope":0.}]},
        "construction":{"working_space_reference":"pipe_outer","working_space_left":.8,"working_space_right":.8,
            "excavation_slope_left":1.,"excavation_slope_right":1.,"bedding_thickness":0.,"bedding_extension":0.,"target_mode":"restore_terrain",
            "pipe_seat":{"enabled":True,"material_role":"bedding","bottom_width_mode":"trench_bottom","support_angle":120.,"base_thickness":.2}}}
    result=calculate_network_sections(tin,{"alignment":build_ip_alignment([{"x":0.,"y":0.},{"x":10.,"y":0.}]),"assets":[asset]},
        profile_step=10.,sampling_mode="fixed",max_refinements=0,overlap_policy="independent_sections")
    assert queries[0]==pytest.approx((-1.875,1.875))
    assert np.asarray(result.sections[0]["construction_floor"])==pytest.approx(np.array([[-1.25,8.85],[1.25,8.85]]))
