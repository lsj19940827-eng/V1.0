"""Circular cuts preserve the route grid and integrate real one-sided TIN cuts."""
from copy import deepcopy
import math

import numpy as np
import pytest
from shapely.geometry import shape

from test_fixed_spacing_sections import source, terrain
from 土石方计算.services.network_alignment import build_ip_alignment, NetworkAlignment
from 土石方计算.services.network_section_calculator import (
    calculate_network_sections, section_result_publishable, _Sections,
    CURVE_MAX_CHORD_HEIGHT_M, CURVE_MAX_TURN_ANGLE_DEG,
    CURVE_STATION_MERGE_TOLERANCE_M, FIXED_SAMPLING_CONTRACT, FIXED_SAMPLING_POLICY,
)


def curved_case(radius=10., turn=1., start=0., offset=0.):
    alignment=build_ip_alignment([{"x":0.,"y":0.},
        {"x":30.,"y":0.,"turn_radius":radius},{"x":30.,"y":turn*30.}],start_station=start)
    case=source(alignment.total_length)
    case["alignment"]=alignment
    asset=case["assets"][0]
    asset.update(station_start=start,station_end=alignment.end_station,station_offset=offset)
    asset["profile_points"]=[{"station":start,"elevation":8.},
        {"station":alignment.end_station,"elevation":8.}]
    return case


def calculate(case,ground=None,step=20.):
    return calculate_network_sections(ground or terrain(),case,sampling_mode="fixed",profile_step=step,
        overlap_policy="independent_sections",max_refinements=7,lateral_refinement=True)


def assert_arc_limits(result,alignment,step=20.):
    stations=sorted({s["station"] for s in result.sections})
    for arc in (e for e in alignment.elements if e["kind"]=="arc"):
        a,b=arc["station_start"],arc["station_end"]
        active=[s for s in stations if a<=s<=b]
        assert active[0]==a and active[-1]==b
        for lo,hi in zip(active,active[1:]):
            angle=(hi-lo)/arc["radius"]
            assert math.degrees(angle)<=CURVE_MAX_TURN_ANGLE_DEG+1e-8
            assert arc["radius"]*(1-math.cos(angle/2))<=CURVE_MAX_CHORD_HEIGHT_M+1e-9
            assert hi-lo<=step+1e-8


@pytest.mark.parametrize("radius",[3.,10.,100.])
@pytest.mark.parametrize("turn",[-1.,1.])
def test_left_right_arcs_use_exact_alignment_and_bounded_real_cuts(radius,turn,monkeypatch):
    # A sufficiently long tangent accommodates the large-radius case.
    case=curved_case(min(radius,10.),turn)
    if radius>20:
        alignment=build_ip_alignment([{"x":-200.,"y":0.},
            {"x":0.,"y":0.,"turn_radius":radius},{"x":0.,"y":turn*200.}])
        case["alignment"]=alignment;case["assets"][0]["station_end"]=alignment.end_station
        case["assets"][0]["profile_points"][-1]["station"]=alignment.end_station
        ground=terrain();ground.points[:,:2]*=10
    else:ground=terrain()
    original=_Sections.exact;calls=[]
    def traced(self,part,station,side="right"):
        calls.append((station,side))
        return original(self,part,station,side)
    monkeypatch.setattr(_Sections,"exact",traced)
    before=case["alignment"].to_dict()
    result=calculate(case,ground)
    assert len(calls)==len(result.sections)
    assert len(result.convergence_history)==1 and not result.converged
    assert result.validation["overlap_policy"]=="independent_sections"
    assert result.validation["lateral_refinement"] is False
    assert result.validation["fixed_sampling_contract"]==FIXED_SAMPLING_CONTRACT
    assert result.validation["sampling_policy"]==FIXED_SAMPLING_POLICY
    assert case["alignment"].to_dict()==before
    for section in result.sections:
        assert section["center_xy"]==pytest.approx(case["alignment"].get_xy_at_station(section["station"]))
        angle=case["alignment"].get_tangent_angle_at_station(section["station"])
        assert section["tangent"]==pytest.approx([math.cos(angle),math.sin(angle)],abs=1e-9)
    assert_arc_limits(result,case["alignment"])
    assert section_result_publishable(result.to_dict())


def test_short_arc_previously_skipped_by_grid_is_cut_and_integrated():
    case=curved_case(3.)
    arc=next(e for e in case["alignment"].elements if e["kind"]=="arc")
    assert arc["length"]<20 and int(arc["station_start"]//20)==int(arc["station_end"]//20)
    result=calculate(case,terrain(True))
    assert sum(arc["station_start"]<s["station"]<arc["station_end"] for s in result.sections)>2
    lookup={s["section_id"]:s for s in result.sections}
    for segment in result.segments:
        ends=[lookup[segment[k]] for k in ("start_section_id","end_section_id")]
        assert segment["excavation_volume"]==pytest.approx(segment["length"]*
            sum(s["roles"]["excavation"]["weighted_area"] for s in ends)/2)
    assert result.validation["curve_sampling"]["added_section_count"]>0
    assert result.validation["curve_sampling"]==result.convergence_history[0]["curve_sampling"]


@pytest.mark.parametrize("turn",[-1.,1.])
def test_curvature_jump_uses_one_sided_weights_for_asymmetric_opening(turn):
    case=curved_case(10.,turn)
    case["assets"][0]["construction"].update(working_space_left=.2,working_space_right=1.1)
    result=calculate(case)
    sample=result.sections[0]["roles"]["excavation"]
    area,moment=sample["area"],sample["first_moment_u"]
    assert abs(moment)>.1
    sweep=sum(e["sweep_angle"] for e in case["alignment"].elements if e["kind"]=="arc")
    assert result.quantities["excavation_volume"]==pytest.approx(
        area*case["alignment"].total_length+moment*sweep,rel=1e-10)
    arc=next(e for e in case["alignment"].elements if e["kind"]=="arc")
    for position in (arc["station_start"],arc["station_end"]):
        values=[s for s in result.sections if s["station"]==position]
        assert {s["side"] for s in values}=={"left","right"}
        assert len({s["roles"]["excavation"]["weighted_area"] for s in values})==2


def test_reverse_adjacent_arcs_and_cross_asset_grid_phase():
    case=source()
    alignment=build_ip_alignment([{"x":0.,"y":0.},{"x":20.,"y":0.,"turn_radius":5.},
        {"x":20.,"y":20.,"turn_radius":5.},{"x":40.,"y":20.}])
    case["alignment"]=alignment
    first=case["assets"][0];first.update(station_end=23.)
    second=deepcopy(first);second.update(asset_id="b",station_start=23.,station_end=alignment.end_station)
    for asset in (first,second):asset["profile_points"]=[{"station":0.,"elevation":8.},
        {"station":alignment.end_station,"elevation":8.}]
    case["assets"]=[first,second]
    result=calculate(case)
    assert {0.,20.,23.}<=set(s["station"] for s in result.sections if s["asset_id"]=="a")
    assert {23.,40.,alignment.end_station}<=set(s["station"] for s in result.sections if s["asset_id"]=="b")
    assert result.validation["curve_sampling"]["arc_count"]==2
    assert_arc_limits(result,alignment)


def test_nonzero_start_and_station_offset_preserve_original_grid():
    case=curved_case(10.,start=100.25,offset=13.25)
    result=calculate(case)
    assert {113.25,133.25,153.25}<={s["station"] for s in result.sections}
    assert_arc_limits(result,case["alignment"])


def test_midpoint_merges_with_grid_and_grid_merges_with_true_bc_ec():
    case=curved_case()
    arc=next(e for e in case["alignment"].elements if e["kind"]=="arc")
    midpoint=(arc["station_start"]+arc["station_end"])/2
    case["assets"][0]["station_offset"]=midpoint+.0005
    result=calculate(case)
    matching=[s for s in result.sections if "curve_midpoint" in s["sampling_reasons"]]
    assert len(matching)==1 and matching[0]["station"]==midpoint+.0005
    assert "route_grid" in matching[0]["sampling_reasons"] and not matching[0]["curve_added"]
    for endpoint, reason in ((arc["station_start"], "curve_start"), (arc["station_end"], "curve_end")):
        case["assets"][0]["station_offset"]=endpoint-.0005
        result=calculate(case)
        assert all(s["station"] != endpoint-.0005 for s in result.sections)
        cuts = [s for s in result.sections if s["station"] == endpoint]
        assert {s["side"] for s in cuts} == {"left","right"}
        assert all({reason, "route_grid"} <= set(s["sampling_reasons"]) for s in cuts)
        assert all(seg["length"] > .001 for seg in result.segments)


def test_curve_midpoint_prefers_existing_construction_interface_within_one_millimetre():
    case=curved_case()
    arc=next(e for e in case["alignment"].elements if e["kind"]=="arc")
    middle=(arc["station_start"]+arc["station_end"])/2
    boundary=middle-.0005
    case["assets"][0]["section"]["discrete_components"]=[{
        "component_id":"small_member","name":"构件","material":"concrete","grade":"C25",
        "station_start":boundary,"station_end":boundary+1.,"offset":0.,"width":.2,
        "bottom_elevation":7.,"top_elevation":8.,"excavate":False}]
    result=calculate(case)
    values=[s for s in result.sections if "curve_midpoint" in s["sampling_reasons"]]
    assert len(values)==2 and all(s["station"]==boundary for s in values)
    assert all("construction_interface" in s["sampling_reasons"] and not s["curve_added"] for s in values)


def test_boundary_on_original_grid_counts_added_one_sided_record():
    case=curved_case()
    arc=next(e for e in case["alignment"].elements if e["kind"]=="arc")
    assert arc["station_start"]==20.
    result=calculate(case)
    values={s["side"]:s for s in result.sections if s["station"]==20.}
    assert values["left"]["curve_added"] and not values["right"]["curve_added"]
    assert not any(s["curve_station_added"] for s in values.values())
    summary=result.validation["curve_sampling"]
    assert summary["added_section_count"]==sum(s["curve_added"] for s in result.sections)
    assert section_result_publishable(result.to_dict())


def test_tiny_radius_retains_points_needed_for_five_degree_limit():
    case=curved_case(.01)
    case["assets"][0]["workbench_geometry"]=False
    result=calculate(case)
    assert_arc_limits(result,case["alignment"])


def test_contiguous_micro_arc_chain_preserves_boundaries_without_transitive_merge():
    elements=[]
    radius=10.;sweep=.00005;position=0.
    for i in range(16):
        first=i*sweep;last=first+sweep;end=position+radius*sweep
        elements.append({"kind":"arc","station_start":position,"station_end":end,
            "length":radius*sweep,"center_xy":[0.,0.],"radius":radius,
            "start_angle":first,"sweep_angle":sweep,
            "start_xy":[radius*math.cos(first),radius*math.sin(first)],
            "end_xy":[radius*math.cos(last),radius*math.sin(last)]})
        position=end
    case=source(position);case["alignment"]=NetworkAlignment(elements,[])
    case["assets"][0]["workbench_geometry"]=False
    result=calculate(case)
    expected={e["station_start"] for e in elements}|{position}
    assert {s["station"] for s in result.sections}==expected
    assert result.validation["curve_sampling"]["arc_count"]==16
    assert all(s["length"]>0 for s in result.segments)
    assert sum(s["length"] for s in result.segments)==pytest.approx(position)
    assert section_result_publishable(result.to_dict())


def test_new_curve_cuts_query_actual_nonplanar_tin_instead_of_interpolating_end_sections():
    case=curved_case(10.)
    ground=terrain(True)
    result=calculate(case,ground)
    actual=[s for s in result.sections if s["curve_added"] and "curve_midpoint" in s["sampling_reasons"]]
    assert actual
    section=actual[0]
    # The saved ground is the original triangulation at this real section,
    # rather than a loft of the two coarse endpoint section ordinates.
    from 土石方计算.core.tin_interpolator import TINInterpolator
    interp=TINInterpolator(ground)
    normal=np.array([section["tangent"][1],-section["tangent"][0]])
    for u,z in section["ground_points"]:
        xy=np.asarray(section["center_xy"])+u*normal
        assert z==pytest.approx(interp.query(float(xy[0]),float(xy[1])),abs=1e-8)
    assert result.quantities["excavation_volume"]==pytest.approx(sum(s["excavation_volume"] for s in result.segments))


def test_old_contract_or_missing_curve_evidence_cannot_be_published():
    payload=calculate(curved_case()).to_dict()
    assert section_result_publishable(payload)
    payload["validation"]["fixed_sampling_contract"]="route_grid_1"
    assert not section_result_publishable(payload)
