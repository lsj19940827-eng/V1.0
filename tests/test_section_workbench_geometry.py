"""Independent geometry/quantity anchors for the section-only workbench."""
from copy import deepcopy
import json
import math

import numpy as np
import pytest
from shapely.geometry import shape

from 土石方计算.models.terrain import TINModel
from 土石方计算.services.network_alignment import build_ip_alignment
from 土石方计算.services.network_alignment import NetworkAlignment
from 土石方计算.services.section_geometry import section_structure, add_foundation_materials
from 土石方计算.services.workbench_calculator import (calculate_workbench, query_workbench_section,
    prepare_workbench_inputs, DEFAULT_ACCURACY, _finalize_workbench)
from 土石方计算.services.network_project import calculate_network_request
from 土石方计算.services.network_section_calculator import calculate_network_sections


def terrain(tilt=0):
    points=np.array([[-100,-100,10+100*tilt],[100,-100,10+100*tilt],
                     [100,100,10-100*tilt],[-100,100,10-100*tilt]],float)
    return TINModel(points,np.array([[0,1,2],[0,2,3]]))


def asset(kind="rectangular_culvert", z=8):
    return {"asset_id":"a","name":"解析参照","section_type":kind,"enabled":True,"station_start":0.,"station_end":10.,
        "section":{"inner_width":2.,"inner_height":1.,"wall_thickness":.2,"base_thickness":.2,
                   "roof_thickness":.2,"inner_radius":.5,"u_arc_angle_degrees":152.,"u_side_angle_degrees":14.},
        "construction":{"target_mode":"restore_terrain","installation_mode":"buried","working_space_left":.5,"working_space_right":.5,
            "bedding_thickness":.1,"bedding_extension":.2,"excavation_slope_left":0.,"excavation_slope_right":0.},
        "profile_points":[{"station":0.,"elevation":z},{"station":10.,"elevation":z}]}


def network(a):
    return {"schema_version":"1.0","alignment":build_ip_alignment([{"x":0,"y":0},{"x":10,"y":0}]),"assets":[a]}


ACCURACY={"profile_step":2.,"relative_tolerance":1e-6,"absolute_tolerance":1e-7,"max_refinements":4,"arc_segments":256}


def legacy_engineering_sections(tin,inputs,*,accuracy,include_independent_pits=False):
    """Keep analytical coverage of historical adaptive quantities at its core API."""
    source,prepared,excluded=prepare_workbench_inputs(tin,inputs,include_independent_pits=include_independent_pits)
    settings={**DEFAULT_ACCURACY,"sampling_mode":"adaptive",**accuracy}
    result=calculate_network_sections(tin,prepared,**settings)
    return _finalize_workbench(tin,source,prepared,excluded,result,settings,
        include_independent_pits=include_independent_pits)


def test_independent_wall_base_roof_material_area_excludes_void():
    a=asset();a["workbench_geometry"]=True
    a["section"].update(wall_thickness_left=.1,wall_thickness_right=.4,base_thickness=.3,roof_thickness=.5)
    s=section_structure(a)
    assert s["outer"].bounds==pytest.approx((-1.1,-.3,1.4,1.5))
    assert s["net_void"].area==pytest.approx(2)
    assert s["materials"]["concrete"].area==pytest.approx(2.5*1.8-2)
    assert s["materials"]["concrete"].intersection(s["net_void"]).area==0


def test_u_bottom_arc_and_independent_walls_are_real_materials():
    a=asset("u_channel");a["workbench_geometry"]=True
    a["section"].update(inner_height=1.5,base_thickness=.25,wall_thickness_left=.1,wall_thickness_right=.3)
    s=section_structure(a,arc_segments=512)
    assert s["outer"].bounds[1]==pytest.approx(-.25,abs=1e-6)
    assert s["outer"].bounds[0]!=pytest.approx(-s["outer"].bounds[2])
    assert s["materials"]["concrete"].area==pytest.approx(s["outer"].area-s["net_void"].area)


def test_culvert_hand_quantities_and_saved_schema():
    source=network(asset());frozen=deepcopy(source)
    _,p=calculate_workbench(terrain(),source,accuracy=ACCURACY)
    assert source["assets"]==frozen["assets"]
    assert p["excavation_volume"]==pytest.approx(87.4)
    assert p["backfill_volume"]==pytest.approx(51.)
    assert p["concrete_volume"]==pytest.approx(13.6)
    assert p["bedding_volume"]==pytest.approx(2.8)
    assert all("structure_geometry" in s for s in p["sections"])
    assert p["validation"]["fixed_spacing_complete"]
    assert p["convergence_history"][-1]["checks"]==[]
    json.dumps(p,allow_nan=False)


def test_above_ground_and_half_cut_fill_platforms():
    a=asset("rectangular_channel",10.5)
    a["construction"].update(target_mode="union_terrain",bank_top_width_left=.5,bank_top_width_right=.5,
                              bank_slope_left=.5,bank_slope_right=.5,excavation_slope_left=.5,excavation_slope_right=.5)
    _,p=calculate_workbench(terrain(),network(a),accuracy=ACCURACY)
    assert p["excavation_volume"]==0 and p["embankment_volume"]>0
    a["profile_points"]=[{"station":0,"elevation":9.5},{"station":10,"elevation":9.5}]
    _,p=calculate_workbench(terrain(1.),network(a),accuracy=ACCURACY)
    assert p["excavation_volume"]>0 and p["embankment_volume"]>0
    assert p["total_fill_volume"]==pytest.approx(p["backfill_volume"]+p["embankment_volume"])


@pytest.mark.parametrize("z",[8.,10.5])
def test_zero_platform_and_vertical_cut_fill_keep_valid_final_soil(z):
    a=asset("rectangular_channel",z)
    a["construction"].update(target_mode="union_terrain",bank_top_width_left=0.,bank_top_width_right=0.,
                            bank_slope_left=0.,bank_slope_right=0.)
    _,p=calculate_workbench(terrain(),network(a),accuracy=ACCURACY)
    assert p["validation"]["fixed_spacing_complete"] and not p["validation"]["convergence_checked"]
    assert p["excavation_volume"]>0 if z<10 else p["embankment_volume"]>0
    for s in p["sections"]:
        assert shape(s["construction_geometry"]["target"]).is_valid


def test_mixed_diameter_pipes_share_outer_bottom_and_steel_has_no_concrete():
    a=asset("circular_siphon");a["workbench_geometry"]=True
    a["section"]={"pipes":[{"inner_diameter":1.,"wall_thickness":.1,"material":"steel"},
                               {"inner_diameter":2.,"wall_thickness":.2,"material":"concrete"}],"pipe_spacing":.6}
    a["design_profile"]={"reference":"common_outer_bottom"}
    s=section_structure(a,elevation=5,slope=.3,arc_segments=2048)
    factor=math.hypot(1,.3)
    assert [center[1]-p["outer_diameter"]/2*factor for p,center in zip(s["pipes"],s["pipe_centers"])]==pytest.approx([5,5])
    assert s["pipes"][1]["offset"]-s["pipes"][0]["offset"]==pytest.approx(1.8+.6)
    expected=math.pi*((1.2)**2-1**2)*factor
    assert s["materials"]["concrete"].area==pytest.approx(expected,rel=2e-6)


def test_cross_route_overlap_keeps_both_earth_and_material_quantities():
    n=network(asset());m=deepcopy(n);m["route_id"]="other"
    _,p=calculate_workbench(terrain(),{"networks":[n,m],"pits":[]},
        accuracy={**ACCURACY,"overlap_policy":"independent_sections"})
    assert p["excavation_volume"]==pytest.approx(174.8)
    assert p["backfill_volume"]==pytest.approx(102.)
    assert p["concrete_volume"]==pytest.approx(27.2)
    assert p["bedding_volume"]==pytest.approx(5.6)
    assert p["rows"][1]["excavation_volume"]==pytest.approx(87.4)
    assert p["rows"][1]["concrete_volume"]==pytest.approx(13.6)
    assert all(r["station_start"]==0 for r in p["rows"])


def test_workbench_default_keeps_complete_overlapping_sections_in_calculation_and_query():
    n=network(asset());n["route_id"]="first"
    m=deepcopy(n);m["route_id"]="second"
    inputs={"networks":[n,m],"pits":[]}
    _,p=calculate_workbench(terrain(),inputs,accuracy=ACCURACY)
    assert p["inputs"]["accuracy"]["overlap_policy"]=="independent_sections"
    assert p["excavation_volume"]==pytest.approx(174.8)
    assert p["backfill_volume"]==pytest.approx(102.)
    for s in p["sections"]:
        assert s["roles"]["excavation"]["area"]==pytest.approx(8.74)
        assert s["roles"]["backfill"]["area"]==pytest.approx(5.1)
    record=query_workbench_section(terrain(),inputs,"second::a",5.,accuracy=ACCURACY)
    assert record["roles"]["excavation"]["area"]==pytest.approx(8.74)
    assert record["roles"]["backfill"]["area"]==pytest.approx(5.1)


def pit():
    return {"asset_id":"pit","section_type":"rectangular_pit","placement":{"center_xy":[5,0],"direction":[1,0]},
            "section":{"bottom_length":6.,"bottom_width":4.,"floor_elevation":8.,
                       "foundation_length":3.,"foundation_width":2.,"foundation_height":1.},
            "construction":{"target_mode":"restore_terrain","bedding_thickness":.1,"bedding_extension":0,
                **{f"excavation_slope_{side}":1. for side in ("left","right","front","back")}}}


def test_rectangular_pit_includes_both_end_slopes_by_real_sections():
    _,p=legacy_engineering_sections(terrain(),{"networks":[],"pits":[pit()]},accuracy=ACCURACY,include_independent_pits=True)
    hand=6*4*2+(6+4)*2**2+4*2**3/3
    assert p["excavation_volume"]==pytest.approx(hand,abs=1e-6)
    assert p["concrete_volume"]==pytest.approx(6.)
    assert p["bedding_volume"]==pytest.approx(.6)
    assert p["backfill_volume"]==pytest.approx(hand-6.6)
    assert all(s["coordinate_kind"]=="pit_local_slice" for s in p["sections"])
    assert {s["side"] for s in p["sections"]}=={"left","right"}


def test_query_section_is_explicitly_view_only():
    record=query_workbench_section(terrain(),network(asset()),"a",3.25,accuracy=ACCURACY)
    assert record["view_only"] is True and record["station"]==3.25
    assert record["roles"]["excavation"]["area"]==pytest.approx(8.74)


def test_legacy_solid_entry_is_closed_and_cancel_never_publishes():
    with pytest.raises(ValueError,match="只允许断面法"):
        calculate_network_request(terrain(),network(asset()),method="legacy_solid")
    with pytest.raises(ValueError,match="取消"):
        calculate_workbench(terrain(),network(asset()),cancelled=lambda:True)


def test_material_overlap_and_missing_thickness_are_rejected():
    a=asset();a["workbench_geometry"]=True
    s=section_structure(a)
    with pytest.raises(ValueError,match="垫层"):
        add_foundation_materials(s,{"bedding_thickness":.1,"encasement":{"bottom_thickness":.2}})
    del a["section"]["base_thickness"]
    with pytest.raises(ValueError,match="底板"):
        section_structure(a)


def test_true_vertical_bend_unequal_pipes_geometry_and_material_space_length():
    a=asset("circular_siphon");a["section"]={"pipes":[
        {"inner_diameter":1.,"wall_thickness":.1,"material":"concrete"},
        {"inner_diameter":2.,"wall_thickness":.2,"material":"concrete"}],"pipe_spacing":.5}
    a["design_profile"]={"reference":"common_outer_bottom","elements":[
        {"kind":"arc","station_start":0.,"station_end":10.,"center_station":5.,
         "center_elevation":25.,"radius":10.,"branch":-1}]}
    a["construction"].update(working_space_left=.2,working_space_right=.2,bedding_thickness=.1,bedding_extension=0,
        topsoil_stripping_thickness_m=0.)
    t=terrain();t.points[:,2]=20.
    _,p=legacy_engineering_sections(t,network(a),accuracy={**ACCURACY,"max_refinements":6,"arc_segments":512})
    expected=math.pi*(.6**2-.5**2)*(2*9.4*math.asin(5/9.4))+math.pi*(1.2**2-1.**2)*(2*8.8*math.asin(5/8.8))
    assert p["concrete_volume"]==pytest.approx(expected,rel=1e-6)
    s=query_workbench_section(t,network(a),"a",5.,accuracy=ACCURACY)
    outside=shape(s["structure_geometry"]["outer"])
    assert outside.bounds[1]==pytest.approx(15.)
    assert s["structure_geometry"]["pipe_centers"][1][1]==pytest.approx(16.2)
    assert p["sections"][0]["roles"]["concrete"]["quantity_method"]=="normal_material_area_actual_spatial_axis_length"


def test_pit_four_sided_berms_match_independent_horizontal_area_integral():
    a=pit()
    for side in ("left","right","front","back"):
        a["construction"]["excavation_stages_"+side]=[
            {"height":1.,"slope":1.,"berm_width":1.},
            {"height":1.,"slope":1.,"berm_width":0}]
    _,p=legacy_engineering_sections(terrain(),{"networks":[],"pits":[a]},accuracy=ACCURACY,include_independent_pits=True)
    assert p["excavation_volume"]==pytest.approx(134+2/3,abs=1e-6)


def test_structure_offset_base_retains_less_original_soil_than_flat_trench():
    a=asset("circular_siphon")
    a["section"]={"inner_diameter":1.,"wall_thickness":.1,"pipe_count":1,"pipe_spacing":0,"material":"steel"}
    a["construction"].update(bedding_thickness=0,bedding_extension=0,working_space_left=0,working_space_right=0)
    _,flat=calculate_workbench(terrain(),network(a),accuracy=ACCURACY)
    a["construction"].update(excavation_base_mode="offset",excavation_clearance=0)
    _,offset=calculate_workbench(terrain(),network(a),accuracy=ACCURACY)
    assert 0<offset["excavation_volume"]<flat["excavation_volume"]
    assert offset["concrete_volume"]==0


def test_fixed_spacing_uses_real_endpoint_sections_without_auto_sampling_small_ridge():
    xs=[0,4.,4.1,4.2,10]
    xyz=np.array([[x,y,10+(2 if x==4.1 else 0)] for x in xs for y in (-20,20)],float)
    tri=[]
    for i in range(4):tri.extend([[2*i,2*i+2,2*i+3],[2*i,2*i+3,2*i+1]])
    t=TINModel(xyz,np.array(tri))
    a=asset();a["construction"].update(working_space_left=0,working_space_right=0,bedding_extension=0,bedding_thickness=0)
    _,p=calculate_workbench(t,network(a),accuracy={**ACCURACY,"profile_step":20.})
    assert p["excavation_volume"]==pytest.approx(2.4*10*2.2,abs=1e-6)
    assert [s["station"] for s in p["sections"]]==[0.,10.]


def test_wide_excavation_crossing_quarter_curve_center_uses_physical_area():
    radius=10.;length=radius*math.pi/2
    alignment=NetworkAlignment([{"kind":"arc","station_start":0.,"station_end":length,"length":length,
        "center_xy":[0.,0.],"radius":radius,"start_angle":0.,"sweep_angle":math.pi/2}],[])
    a=asset();a["station_end"]=length
    a["profile_points"][-1]["station"]=length
    a["construction"].update(bedding_thickness=0,bedding_extension=0,working_space_left=13.8,working_space_right=13.8)
    _,p=calculate_workbench(terrain(),{"schema_version":"1.0","alignment":alignment,"assets":[a]},accuracy=ACCURACY)
    # The negative-radius part maps into the opposite quadrant, with no
    # duplicate area. A quarter disk R=25 and opposite quarter disk R=5.
    assert p["excavation_volume"]==pytest.approx(2.2*math.pi/4*(25**2+5**2),rel=1e-6)


@pytest.mark.parametrize("kind",["pipe","pressure_pipe","siphon"])
def test_pressure_pipe_missing_material_stays_pending(kind):
    a=asset("circular_culvert");a["kind"]=kind
    a["section"]={"inner_diameter":1.,"wall_thickness":.1}
    with pytest.raises(ValueError,match="缺少管材"):
        prepare_workbench_inputs(terrain(),network(a))
    a["section"]["pipes"]=[{"inner_diameter":1.,"wall_thickness":.1,"material":"steel"},
                           {"inner_diameter":.5,"wall_thickness":.1}]
    with pytest.raises(ValueError,match="第2根.*缺少管材"):
        prepare_workbench_inputs(terrain(),network(a))


@pytest.mark.parametrize("mode",["exposed","elevated"])
def test_aboveground_pipe_excluded_before_material_or_ground_validation(mode):
    n=network(asset());a=asset("circular_siphon");a.update(asset_id="above",kind="pipe")
    a["section"]={};a["construction"]={"installation_mode":mode};n["assets"].append(a)
    _,prepared,excluded=prepare_workbench_inputs(terrain(),n)
    assert [a["asset_id"] for a in prepared["assets"]]==["a"]
    assert excluded[0]["asset_id"]=="above" and "架空" in excluded[0]["reason"]


def test_legacy_gate_conversion_keeps_unknown_dimensions_pending():
    from 土石方计算.services.pit_sections import legacy_gate_as_pit
    a=asset("box_foundation");a["section"]={"foundation_width":3.,"foundation_height":1.}
    n=network(a)
    draft=legacy_gate_as_pit(a,n["alignment"],strict=False)
    assert draft["section_type"]=="rectangular_pit"
    assert draft["placement"]["center_xy"]==[5.,0.]
    assert draft["section"]["floor_elevation"]==pytest.approx(7.9)
    assert "section.foundation_length" in draft["missing_fields"]
    with pytest.raises(ValueError,match="闸基.*待补齐"):
        prepare_workbench_inputs(terrain(),n,include_independent_pits=True)
    a["section"].update(foundation_length=4.,bottom_width=4.,bottom_length=5.)
    a["construction"].update(excavation_slope_front=.5,excavation_slope_back=.5)
    _,prepared,_=prepare_workbench_inputs(terrain(),n,include_independent_pits=True)
    assert prepared["assets"][0]["section_type"]=="rectangular_pit"


def test_fixed_profile_material_preserves_space_length_without_extra_profile_sections():
    a=asset("circular_siphon");a["kind"]="pipe"
    a["section"]={"inner_diameter":1.,"wall_thickness":.1,"material":"concrete"}
    a["profile_points"]=[{"station":0.,"elevation":7.},{"station":5.,"elevation":7.},
                         {"station":10.,"elevation":8.}]
    _,p=calculate_workbench(terrain(),network(a),accuracy={**ACCURACY,"profile_step":20.})
    expected=math.pi*(.6**2-.5**2)*(5+math.hypot(5,1))
    assert p["concrete_volume"]==pytest.approx(expected,rel=1e-8)
    assert [s["station"] for s in p["sections"]]==[0.,10.]


def test_local_original_face_arc_events_match_full_original_tin_edges():
    from 土石方计算.core.terrain_sections import TerrainSectionIndex
    from 土石方计算.services.network_section_calculator import _arc_terrain_events
    from 土石方计算.services.design_profiles import _arc_terrain_breaks
    t=terrain()
    e={"kind":"arc","station_start":0.,"station_end":15.7,"length":15.7,
       "center_xy":[3.,4.],"radius":10.,"start_angle":.2,"sweep_angle":1.57}
    new=sorted(_arc_terrain_events(TerrainSectionIndex(t),e))
    old=sorted(_arc_terrain_breaks(t,e,{"offset":0.})[0])
    assert new==pytest.approx(old,abs=1e-9)


def test_full_circle_wide_excavation_keeps_each_folded_section_without_deduction():
    radius=10.;length=radius*2*math.pi
    alignment=NetworkAlignment([{"kind":"arc","station_start":0.,"station_end":length,"length":length,
        "center_xy":[0.,0.],"radius":radius,"start_angle":0.,"sweep_angle":2*math.pi}],[])
    a=asset();a["station_end"]=length;a["profile_points"][-1]["station"]=length
    a["construction"].update(bedding_thickness=0,bedding_extension=0,working_space_left=13.8,working_space_right=13.8)
    _,p=calculate_workbench(terrain(),{"schema_version":"1.0","alignment":alignment,"assets":[a]},
        accuracy={**ACCURACY,"profile_step":10.,"lateral_step":1.})
    # Integral of abs(1+u/R) on u=[-15,15], around a complete R=10 circle.
    # The folded inner disk is retained under independent-section takeoff.
    assert p["excavation_volume"]==pytest.approx(2.2*math.pi*(25**2+5**2),rel=1e-6)


def test_restore_only_pit_rejects_foundation_floating_above_original_ground():
    a=pit();a["section"]["floor_elevation"]=10.5
    with pytest.raises(ValueError,match="坑底高于.*原地面"):
        calculate_workbench(terrain(),{"networks":[],"pits":[a]},accuracy=ACCURACY,include_independent_pits=True)


def test_pit_material_end_events_preserve_exact_mass_after_noninteger_origin_shift():
    a=pit();a["section"]["floor_elevation"]=7.137
    a["construction"]["bedding_extension"]=.2
    _,p=calculate_workbench(terrain(),{"networks":[],"pits":[a]},accuracy=ACCURACY,include_independent_pits=True)
    assert p["bedding_volume"]==pytest.approx(2.4*3.4*.1,abs=1e-10)
    assert p["concrete_volume"]==pytest.approx(2*3*1.,abs=1e-10)


def test_bounded_exact_cache_recomputes_same_hand_overlap_quantities(monkeypatch):
    from 土石方计算.services.network_section_calculator import _Sections
    original=_Sections.__init__;evaluators=[]
    def bounded(self,*args,**kwargs):
        original(self,*args,**kwargs);self.cache_limit=3;evaluators.append(self)
    monkeypatch.setattr(_Sections,"__init__",bounded)
    n=network(asset());other=deepcopy(n);other["route_id"]="duplicate"
    _,p=calculate_workbench(terrain(),{"networks":[n,other],"pits":[]},accuracy=ACCURACY)
    assert p["excavation_volume"]==pytest.approx(174.8)
    assert p["backfill_volume"]==pytest.approx(102.)
    assert p["concrete_volume"]==pytest.approx(27.2)
    assert all(len(e.cache)<=3 for e in evaluators)


def test_required_construction_values_do_not_silently_turn_into_zero():
    n=network(asset());del n["assets"][0]["construction"]["working_space_left"]
    with pytest.raises(ValueError,match="待补齐.*working_space_left"):
        calculate_workbench(terrain(),n,accuracy=ACCURACY)
    a=asset("circular_siphon");a["section"]={"inner_diameter":1.,"wall_thickness":.1,"material":"steel"}
    del a["construction"]["installation_mode"]
    # Unassigned ordinary pipes now adopt the documented general buried scheme.
    # The choice is recorded in the new snapshot, never inserted into the source.
    _, payload=calculate_workbench(terrain(),network(a),accuracy=ACCURACY)
    adopted=payload["inputs"]["workbench"]["networks"][0]["assets"][0]
    assert adopted["construction"]["installation_mode"]=="buried"
    assert adopted["section_scheme_binding"]
    assert "installation_mode" not in a["construction"]


def test_legacy_round_culvert_inner_invert_is_not_mistaken_for_axis_height():
    a=asset("circular_culvert");a["workbench_geometry"]=True
    a["alignment"]={"elevation_reference":"inner_invert"}
    a["section"]={"pipes":[{"inner_diameter":1.,"wall_thickness":.1,"material":"concrete"},
                            {"inner_diameter":2.,"wall_thickness":.2,"material":"concrete"}],"pipe_spacing":.5}
    s=section_structure(a,elevation=8.,slope=.3,arc_segments=2048)
    factor=math.hypot(1.,.3)
    assert s["pipe_centers"][0][1]==pytest.approx(8+.5*factor)
    assert s["pipes"][0]["outer_bottom"]==pytest.approx(8-.1*factor)
    assert s["pipes"][1]["outer_bottom"]==pytest.approx(8-.1*factor)
    assert s["net_void"].geoms[0].bounds[1]==pytest.approx(8.)


def test_first_version_retains_pit_and_gate_source_but_excludes_all_their_quantities():
    n=network(asset());gate=asset("box_foundation");gate["asset_id"]="gate"
    gate["section"]={};n["assets"].append(gate)
    inline_pit=pit();inline_pit["asset_id"]="inline-pit";n["assets"].append(inline_pit)
    _,p=calculate_workbench(terrain(),{"networks":[n],"pits":[pit()]},accuracy=ACCURACY)
    assert p["concrete_volume"]==pytest.approx(13.6)
    assert {e["asset_id"] for e in p["excluded_assets"]}=={"gate","pit","inline-pit"}
    assert all(e["code"]=="pit_deferred_first_version" for e in p["excluded_assets"])
    assert p["inputs"]["workbench"]["pits"][0]["section"]["bottom_length"]==6
    assert {r["asset_id"] for r in p["rows"]}=={"a"}


@pytest.mark.parametrize("wall,lining,area",[
    ("steel","concrete",math.pi*(.55**2-.5**2)),
    ("concrete","steel",math.pi*(.65**2-.55**2)),
    ("concrete","same_as_wall",math.pi*(.65**2-.5**2)),("steel","other",0.)])
def test_pipe_lining_material_counts_only_real_concrete_rings(wall,lining,area):
    a=asset("circular_siphon");a["kind"]="pipe"
    a["section"]={"inner_diameter":1.,"wall_thickness":.1,"lining_thickness":.05,
                   "material":wall,"lining_material":lining}
    a["profile_points"]=[{"station":0.,"elevation":7.},{"station":10.,"elevation":9.}]
    _,p=calculate_workbench(terrain(),network(a),accuracy=ACCURACY)
    assert p["concrete_volume"]==pytest.approx(area*math.hypot(10,2),abs=1e-8)
    assert p["sections"][0]["structure_geometry"]["pipes"][0]["outer_diameter"]==pytest.approx(1.3)


def test_nonzero_unknown_lining_material_is_pending_not_zero_concrete():
    a=asset("circular_siphon");a["kind"]="pipe"
    a["section"]={"inner_diameter":1.,"wall_thickness":.1,"lining_thickness":.05,"material":"steel"}
    with pytest.raises(ValueError,match="lining_material"):
        calculate_workbench(terrain(),network(a),accuracy=ACCURACY)


def test_canonical_round_culvert_inner_invert_preserves_void_and_material_length():
    a=asset("circular_culvert");a["section"]={"pipes":[
        {"inner_diameter":1.,"wall_thickness":.1,"material":"concrete"},
        {"inner_diameter":2.,"wall_thickness":.2,"material":"concrete"}],"pipe_spacing":.5}
    a["design_profile"]={"reference":"inner_invert","elements":[{"kind":"line","station_start":0.,
        "station_end":10.,"z_start":4.,"slope":.2}]}
    _,p=calculate_workbench(terrain(),network(a),accuracy=ACCURACY)
    expected=math.pi*(.6**2-.5**2+1.2**2-1.)*math.hypot(10,2)
    assert p["concrete_volume"]==pytest.approx(expected,rel=1e-9)
    record=query_workbench_section(terrain(),network(a),"a",0,accuracy=ACCURACY)
    assert min(z for ring in shape(record["structure_geometry"]["net_void"]).geoms for x,z in ring.exterior.coords)==pytest.approx(4.)


def test_legacy_adaptive_refines_failed_intervals_with_same_thresholds_as_uniform_reference():
    a=asset("circular_siphon");a["kind"]="pipe"
    a["section"]={"inner_diameter":1.,"wall_thickness":.1,"material":"concrete"}
    a["design_profile"]={"reference":"pipe_axis","elements":[{"kind":"arc","station_start":0.,
        "station_end":10.,"center_station":5.,"center_elevation":25.,"radius":6.5,"branch":-1}]}
    t=terrain();t.points[:,2]=30.
    settings={**ACCURACY,"profile_step":5.,"relative_tolerance":1e-5,"absolute_tolerance":1e-6,"max_refinements":7}
    _,adaptive=legacy_engineering_sections(t,network(a),accuracy={**settings,"refinement_strategy":"adaptive"})
    _,uniform=legacy_engineering_sections(t,network(a),accuracy={**settings,"refinement_strategy":"uniform"})
    hand=math.pi*(.6**2-.5**2)*13*math.asin(5/6.5)
    assert adaptive["concrete_volume"]==pytest.approx(hand,rel=1e-5)
    assert adaptive["concrete_volume"]==pytest.approx(uniform["concrete_volume"],rel=1e-5)
    assert any(h["refined_interval_count"]>0 for h in adaptive["convergence_history"])
    assert len(adaptive["sections"])<=len(uniform["sections"])
    assert sum(s["length"] for s in adaptive["segments"])==pytest.approx(10.)
    assert adaptive["validation"]["relative_tolerance"]==uniform["validation"]["relative_tolerance"]==1e-5
