"""Independent crown-start excavation checks for U/trapezoidal channels."""
from copy import deepcopy

import pytest
from shapely.geometry import box

from 土石方计算.core.construction_geometry import compute_construction_state
from 土石方计算.services.section_geometry import (
    section_structure, add_foundation_materials, construction_on_ground,
)
from 土石方计算.services.construction_templates import build_construction_section


def channel(stype):
    return {"section_type":stype,"workbench_geometry":True,
        "section":{"inner_width":1.,"inner_height":2.,"inner_radius":.6,
            "inner_side_slope":.75,"wall_thickness":.1,"base_thickness":.1},
        "construction":{"bedding_thickness":0.,"bedding_extension":0.,
            "working_space_left":.7,"working_space_right":.9,
            "bank_top_width_left":.4,"bank_top_width_right":.8,
            "excavation_slope_left":.5,"excavation_slope_right":1.,
            "bank_slope_left":1.,"bank_slope_right":1.,"target_mode":"union_terrain"}}


def prepare(asset,ground=None):
    s=add_foundation_materials(section_structure(asset,arc_segments=256),asset["construction"])
    p=construction_on_ground(asset,s,ground or [(-50.,5.),(50.,5.)],bottom=-10.,top=10.)
    r=p["roles"]
    state=compute_construction_state(p["soil"],r["excavation"],p["target"],
        r["permanent"],r["measured"],area_tolerance=1e-6)
    return s,p,state


@pytest.mark.parametrize("stype",["u_channel","trapezoidal_channel"])
def test_only_crown_platforms_and_upper_slopes_are_excavated(stype):
    a=channel(stype);s,p,state=prepare(a)
    crest=s["outer"].bounds[3]
    lower=p["roles"]["excavation"].intersection(box(-50.,-10.,50.,crest))
    assert lower.symmetric_difference(s["occupancy"]).area < 1e-9
    span=s["occupancy"].bounds[2]-s["occupancy"].bounds[0]+1.2
    rise=5.-crest
    hand=s["occupancy"].area+span*rise+(.5+1.)*rise**2/2
    assert state.excavation.area==pytest.approx(hand)
    assert state.backfill.area < 1e-9
    assert p["floor_path"][0][1]==p["floor_path"][-1][1]==crest
    assert p["daylight"]==pytest.approx([p["floor_path"][0][0]-.5*rise,
                                          p["floor_path"][-1][0]+rise])
    # Bottom working-space settings belong to rectangular channels.
    b=deepcopy(a);b["construction"].update(working_space_left=30.,working_space_right=40.)
    assert prepare(b)[2].excavation.area==pytest.approx(hand)


def test_rectangular_channel_still_starts_at_bottom_working_space():
    a=channel("rectangular_channel");s,p,state=prepare(a)
    assert p["floor_path"][0]==pytest.approx((-.6-.7,-.1))
    assert p["floor_path"][-1]==pytest.approx((.6+.9,-.1))
    assert state.backfill.area>0


def test_outer_mortar_layer_does_not_create_fictitious_crown_backfill():
    a=channel("u_channel")
    a["section"]["component_specs"]=[{"component_id":"mortar","name":"砂浆找平",
        "material":"mortar","unit":"m3","geometry_kind":"outer_offset_layer",
        "offset_m":0.,"thickness_m":.02}]
    s,p,state=prepare(a)
    assert state.backfill.area<1e-9
    below=p["roles"]["excavation"].intersection(box(-50.,-10.,50.,2.))
    assert below.symmetric_difference(s["occupancy"]).area<1e-9


@pytest.mark.parametrize("stype",["u_channel","trapezoidal_channel"])
def test_crown_start_handles_half_cut_half_fill_and_clearance(stype):
    a=channel(stype);s,p,state=prepare(a,[(-50.,14.5),(50.,-10.5)])
    assert state.excavation.area>0 and state.embankment.area>0
    a["construction"]["excavation_clearance"]=.05
    s,p,state=prepare(a)
    assert state.backfill.area>0
    assert p["floor_path"][0][1]==s["outer"].bounds[3]


@pytest.mark.parametrize("stype",["u_channel","trapezoidal_channel"])
def test_prepared_template_uses_same_crown_start(stype):
    a=channel(stype)
    prepared=build_construction_section(a,station=0.,origin=[0.,0.,0.],tangent=[1.,0.],
        settings={"base_z":-10.,"clip_top_z":10.,"arc_segments":256})
    from shapely.geometry import Polygon
    s,_,_=prepare(a)
    below=Polygon(prepared["excavation"][0]).intersection(box(-50.,-10.,50.,2.))
    assert below.symmetric_difference(s["occupancy"]).area<1e-9
