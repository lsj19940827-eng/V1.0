"""Fixed engineering spacing cuts real TIN endpoints and keeps ownership rules."""
from copy import deepcopy

import numpy as np
import pytest

from 土石方计算.models.terrain import TINModel
from 土石方计算.services.network_alignment import build_ip_alignment, NetworkAlignment
from 土石方计算.services.network_section_calculator import (
    calculate_network_sections, NetworkSectionCalculationError, section_result_publishable,
    FIXED_SAMPLING_CONTRACT, _Sections)
from 土石方计算.services.workbench_calculator import calculate_workbench, DEFAULT_ACCURACY
from 土石方计算.services.network_project import calculate_network_request


def terrain(undulating=False):
    xs=np.arange(-50.,101.,5.) if undulating else [-100.,100.]
    points=np.array([[x,y,10.+(.8*np.sin(x/6.)+.005*y if undulating else 0.)]
        for x in xs for y in (-100.,100.)])
    triangles=np.array([[2*i,2*i+2,2*i+3] if side==0 else [2*i,2*i+3,2*i+1]
        for i in range(len(xs)-1) for side in range(2)])
    return TINModel(points,triangles)


def source(length=45.):
    return {"alignment":build_ip_alignment([{"x":0.,"y":0.},{"x":length,"y":0.}]),
        "assets":[{"asset_id":"a","name":"固定间距暗涵","section_type":"rectangular_culvert",
        "station_start":0.,"station_end":length,"enabled":True,"workbench_geometry":True,
        "section":{"inner_width":2.,"inner_height":1.,"wall_thickness":.2,
            "base_thickness":.2,"roof_thickness":.2},
        "construction":{"target_mode":"restore_terrain","installation_mode":"buried",
            "working_space_left":.5,"working_space_right":.5,"bedding_thickness":.1,
            "bedding_extension":.2,"excavation_slope_left":0.,"excavation_slope_right":0.},
        "profile_points":[{"station":0.,"elevation":8.},{"station":length,"elevation":8.}]}]}


@pytest.mark.parametrize("step,stations",[(10.,[0.,10.,20.,30.,40.,45.]),(20.,[0.,20.,40.,45.])])
def test_fixed_spacing_uses_requested_lengths_without_hidden_midpoints(step,stations):
    result=calculate_network_sections(terrain(True),source(),sampling_mode="fixed",profile_step=step,
        max_refinements=0)
    assert [s["station"] for s in result.sections]==stations
    assert len(result.convergence_history)==1
    assert not result.converged and result.publishable
    assert result.validation["convergence_checked"] is False
    assert result.validation["fixed_spacing_complete"] is True
    payload=result.to_dict()
    assert payload["status"]=="READY" and section_result_publishable(payload)
    assert payload["integration_method"]=="exact_tin_average_end_sections"
    for segment in result.segments:
        assert "mid_section_id" not in segment and "mid_station" not in segment
        assert segment["integration_rule"]=="average_end_sections"
        ends=[next(s for s in result.sections if s["section_id"]==segment[k])
            for k in ("start_section_id","end_section_id")]
        expected=segment["length"]*sum(s["roles"]["excavation"]["weighted_area"] for s in ends)/2
        assert segment["excavation_volume"]==pytest.approx(expected)


def test_fixed_uses_uniform_route_grid_across_design_grade_changes():
    case=source()
    case["assets"][0]["profile_points"].insert(1,{"station":7.5,"elevation":7.5})
    result=calculate_network_sections(terrain(),case,sampling_mode="fixed",profile_step=20.)
    assert [s["station"] for s in result.sections]==[0.,20.,40.,45.]
    assert any(s["station_start"]<7.5<s["station_end"] for s in result.segments)
    middle=next(s for s in result.sections if s["station"]==20.)
    assert middle["design_elevation"]==pytest.approx(7.5+.5*(20.-7.5)/(45.-7.5))


def dense_route(length=45):
    case=source(length)
    case["alignment"]=NetworkAlignment([{"kind":"line","station_start":float(i),
        "station_end":float(i+1),"length":1.,"start_xy":[float(i),0.],
        "end_xy":[float(i+1),0.],"tangent_angle":0.} for i in range(length)],[])
    case["assets"][0]["profile_points"]=[{"station":float(i),"elevation":8.+.1*np.sin(i)}
        for i in range(length+1)]
    return case


def test_fixed_does_not_cut_dense_primitive_or_profile_nodes_and_keeps_original_geometry(monkeypatch):
    case=dense_route();before=deepcopy(case["alignment"].to_dict());profile=deepcopy(case["assets"][0]["profile_points"])
    original=_Sections.exact
    calls=[]
    def exact(self,part,station,side="right"):
        assert part["station_start"]<=station<=part["station_end"]
        calls.append(station)
        return original(self,part,station,side)
    monkeypatch.setattr(_Sections,"exact",exact)
    result=calculate_network_sections(terrain(True),case,sampling_mode="fixed",profile_step=20.,
        overlap_policy="independent_sections")
    assert calls==[0.,20.,40.,45.]
    assert len(result.sections)==4 and len(result.segments)==3
    assert result.segments[0]["start_primitive_id"]==0
    assert result.segments[0]["end_primitive_id"]==20
    assert len(result.segments[0]["primitive_ids"])==20
    assert case["alignment"].to_dict()==before and case["assets"][0]["profile_points"]==profile
    assert section_result_publishable(result.to_dict())


def test_route_grid_phase_is_shared_across_assets_and_keeps_short_assets():
    case=source(45.)
    first=case["assets"][0];first["station_end"]=23.
    second=deepcopy(first);second.update(asset_id="b",station_start=23.,station_end=27.)
    third=deepcopy(first);third.update(asset_id="c",station_start=27.,station_end=45.)
    case["assets"]=[first,second,third]
    result=calculate_network_sections(terrain(),case,sampling_mode="fixed",profile_step=20.,
        overlap_policy="independent_sections")
    by_asset=[[s["station"] for s in result.sections if s["asset_id"]==asset] for asset in ("a","b","c")]
    assert by_asset==[[0.,20.,23.],[23.,27.],[27.,40.,45.]]


def test_fixed_grid_keeps_true_curve_boundaries_and_one_sided_frames():
    case=source()
    alignment=build_ip_alignment([{"x":0.,"y":0.},{"x":10.,"y":0.,"turn_radius":3.},
        {"x":10.,"y":20.}])
    case["alignment"]=alignment
    case["assets"][0]["station_end"]=alignment.end_station
    result=calculate_network_sections(terrain(),case,sampling_mode="fixed",profile_step=20.,
        overlap_policy="independent_sections")
    arc=next(e for e in alignment.elements if e["kind"]=="arc")
    stations={s["station"] for s in result.sections}
    assert {0.,20.,alignment.end_station,arc["station_start"],arc["station_end"]}<=stations
    assert arc["station_start"]+arc["length"]/2 in stations
    segment=next(s for s in result.segments if s["station_end"]==20.)
    assert segment["primitive_ids"]==[2]
    end=next(s for s in result.sections if s["section_id"]==segment["end_section_id"])
    assert end["primitive_id"]==2 and end["tangent"]==pytest.approx([0.,1.])
    assert end["center_xy"]==pytest.approx(alignment.get_xy_at_station(20.))
    assert sum(s["length"] for s in result.segments)==pytest.approx(alignment.total_length)
    assert len(result.convergence_history)==1 and not result.converged
    for station in (arc["station_start"],arc["station_end"]):
        assert {s["side"] for s in result.sections if s["station"]==station}=={"left","right"}
    assert section_result_publishable(result.to_dict())


def test_sparse_legacy_spatial_union_uses_exact_foreign_sections_without_extra_output():
    case=dense_route();case["assets"][0]["workbench_geometry"]=False
    single=calculate_network_sections(terrain(),case,sampling_mode="fixed",profile_step=20.,
        overlap_policy="spatial_union",lateral_step=.1)
    other=deepcopy(case["assets"][0]);other["asset_id"]="b";case["assets"].append(other)
    result=calculate_network_sections(terrain(),case,sampling_mode="fixed",profile_step=20.,
        overlap_policy="spatial_union",lateral_step=.1)
    assert len(result.sections)==8
    assert {s["station"] for s in result.sections}=={0.,20.,40.,45.}
    assert result.quantities["excavation_volume"]==pytest.approx(single.quantities["excavation_volume"])
    assert result.assets[1]["excavation_volume"]==pytest.approx(0.,abs=1e-8)
    assert result.validation["overlap_policy"]=="spatial_union"


def test_multiple_route_grid_uses_original_stations_after_internal_offset():
    first=source(45.);second=source(45.);second["route_id"]="second"
    _,payload=calculate_workbench(terrain(),{"networks":[first,second]},
        accuracy={"sampling_mode":"fixed","profile_step":20.,"overlap_policy":"independent_sections"})
    for asset in payload["assets"]:
        stations=sorted(s["station"] for s in payload["sections"] if s["asset_id"]==asset["asset_id"])
        assert stations==[0.,20.,40.,45.]
    assert payload["inputs"]["fixed_sampling_contract"]==FIXED_SAMPLING_CONTRACT
    assert section_result_publishable(payload)


@pytest.mark.parametrize("coupled",[False,True])
def test_hidden_short_curve_keeps_existing_geometry_rejections(coupled):
    case=source()
    radius=3. if coupled else .5
    alignment=build_ip_alignment([{"x":0.,"y":0.},{"x":10.,"y":0.,"turn_radius":radius},
        {"x":10.,"y":20.}])
    case["alignment"]=alignment;asset=case["assets"][0]
    asset["station_end"]=alignment.end_station
    if coupled:
        asset.update(section_type="circular_siphon",kind="pipe")
        asset["section"]={"pipes":[{"outer_diameter":1.2,"wall_thickness":.1,"material":"concrete"}]}
        asset["design_profile"]={"reference":"pipe_axis","elements":[{"kind":"arc",
            "station_start":0.,"station_end":alignment.end_station,"center_station":15.,
            "center_elevation":25.,"radius":50.,"branch":-1}]}
    with pytest.raises(NetworkSectionCalculationError,match="算法尚不支持" if coupled else "曲率中心"):
        calculate_network_sections(terrain(),case,sampling_mode="fixed",profile_step=20.,
            overlap_policy="independent_sections")


def test_fixed_20m_reduces_actual_sections_on_undulating_tin():
    ground=terrain(True);case=source()
    fixed=calculate_network_sections(ground,case,sampling_mode="fixed",profile_step=20.)
    adaptive=calculate_network_sections(ground,case,profile_step=20.,terrain_event_policy="regular",
        max_refinements=1,relative_tolerance=1.,absolute_tolerance=10000.)
    assert adaptive.converged
    assert len(fixed.sections)==4
    assert len(adaptive.sections)>=13
    assert len(fixed.sections)<len(adaptive.sections)/3
    assert len({round(s["ground_points"][0][1],6) for s in fixed.sections})>1


def test_fixed_keeps_discrete_structure_entry_and_exit():
    case=source();asset=case["assets"][0]
    asset.update(section_type="aqueduct_rectangular",kind="aqueduct")
    asset["section"].update(inner_height=2.,wall_thickness_left=.2,wall_thickness_right=.2,
        discrete_components=[{"component_id":"pier","name":"墩身","material":"concrete","grade":"C25",
            "station_start":7.,"station_end":9.,"offset":0.,"width":1.,
            "bottom_elevation":1.,"top_elevation":7.8,"excavate":False}])
    ground=terrain();ground.points[:,2]=1.
    result=calculate_network_sections(ground,case,sampling_mode="fixed",profile_step=20.,
        overlap_policy="independent_sections")
    assert {7.,9.}<={s["station"] for s in result.sections}
    assert all(not (s["station_start"]<k<s["station_end"]) for s in result.segments for k in (7.,9.))
    pier=next(i for i in result.quantity_items if i["component_id"]=="pier")
    assert pier["quantity"]==pytest.approx(13.6)
    assert "Simpson" not in pier["method"]


def test_fixed_keeps_layered_volumes_materials_and_overlap_ownership():
    case=source(10.)
    case["assets"][0]["construction"].update(excavation_layer_mode="surface_thickness",
        overburden_thickness=1.,overburden_slope_left=0.,overburden_slope_right=0.,
        bedrock_slope_left=0.,bedrock_slope_right=0.)
    first=calculate_network_sections(terrain(),case,sampling_mode="fixed",profile_step=20.,lateral_step=.1)
    other=deepcopy(case["assets"][0]);other["asset_id"]="b";case["assets"].append(other)
    overlap=calculate_network_sections(terrain(),case,sampling_mode="fixed",profile_step=20.,lateral_step=.1)
    assert overlap.quantities["excavation_volume"]==pytest.approx(first.quantities["excavation_volume"])
    assert overlap.quantities["concrete_volume"]==pytest.approx(13.6)
    assert overlap.quantities["excavation_volume"]==pytest.approx(
        overlap.quantities["overburden_volume"]+overlap.quantities["bedrock_volume"])
    assert overlap.assets[1]["excavation_volume"]==pytest.approx(0.,abs=1e-8)
    assert sum(i["quantity"] for i in overlap.quantity_items if i["component_id"]=="concrete")==pytest.approx(13.6)


def test_workbench_single_and_multi_route_fixed_results_are_ready():
    case=source(10.)
    accuracy={"sampling_mode":"fixed","profile_step":20.,"overlap_policy":"independent_sections"}
    result,payload=calculate_workbench(terrain(),case,accuracy=accuracy)
    assert not result.converged and payload["converged"] is False
    assert section_result_publishable(payload)
    assert payload["support_validation"]["passed"]
    assert payload["inputs"]["accuracy"]["sampling_mode"]=="fixed"
    other=deepcopy(case);other["route_id"]="second"
    _,multi=calculate_workbench(terrain(),{"networks":[case,other]},accuracy=accuracy)
    assert section_result_publishable(multi)
    assert multi["excavation_volume"]==pytest.approx(2*payload["excavation_volume"])


@pytest.mark.parametrize("multiple_routes",[False,True])
@pytest.mark.parametrize("saved_accuracy",[None,
    {"sampling_mode":"adaptive","max_refinements":7,"lateral_refinement":True}])
def test_new_workbench_runs_cannot_reactivate_removed_refinement(multiple_routes,saved_accuracy):
    case=source();inputs=case
    if multiple_routes:
        other=deepcopy(case);other["route_id"]="second"
        inputs={"networks":[case,other]}
    before=deepcopy(saved_accuracy)
    result,payload=calculate_workbench(terrain(True),inputs,accuracy=saved_accuracy)
    assert saved_accuracy==before
    assert DEFAULT_ACCURACY["sampling_mode"]=="fixed" and DEFAULT_ACCURACY["max_refinements"]==0
    settings=payload["inputs"]["accuracy"]
    assert settings["sampling_mode"]=="fixed" and settings["max_refinements"]==0
    assert settings["lateral_refinement"] is False
    assert payload["validation"]["sampling_mode"]=="fixed"
    assert payload["validation"]["overlap_policy"]=="independent_sections"
    assert payload["validation"]["convergence_checked"] is False
    assert not result.converged and section_result_publishable(payload)
    assert len(payload["convergence_history"])==1
    for row in payload["assets"]:
        assert [s["station"] for s in payload["sections"] if s["asset_id"]==row["asset_id"]]==[0.,20.,40.,45.]


@pytest.mark.parametrize("saved_accuracy",[None,
    {"sampling_mode":"adaptive","max_refinements":7,"lateral_refinement":True}])
def test_new_network_requests_use_fixed_spacing_with_legacy_accuracy(saved_accuracy):
    before=deepcopy(saved_accuracy)
    result,payload=calculate_network_request(terrain(True),source(),accuracy=saved_accuracy)
    assert saved_accuracy==before
    assert [s["station"] for s in result.sections]==[0.,20.,40.,45.]
    assert payload["inputs"]["accuracy"]["sampling_mode"]=="fixed"
    assert payload["inputs"]["accuracy"]["max_refinements"]==0
    assert payload["inputs"]["accuracy"]["lateral_refinement"] is False
    assert payload["validation"]["overlap_policy"]=="independent_sections"
    assert section_result_publishable(payload)


@pytest.mark.parametrize("change",[
    lambda p:p.update(converged=True),
    lambda p:p["validation"].update(fixed_spacing_complete=False),
    lambda p:p["validation"].update(convergence_checked=True),
    lambda p:p.update(integration_method="exact_tin_actual_midpoint_section_integration"),
    lambda p:p["convergence_history"].append(deepcopy(p["convergence_history"][0])),
    lambda p:p.update(sections=[]),
    lambda p:p["validation"].pop("fixed_sampling_contract"),
    lambda p:p["convergence_history"][0].pop("fixed_sampling_contract"),
    lambda p:p["validation"].update(fixed_sampling_contract="route_grid_1"),
    lambda p:p["validation"].pop("curve_sampling"),
    lambda p:p["convergence_history"][0].update(sampling_policy="fixed_spacing"),
    lambda p:p["sections"][0].pop("sampling_reasons"),
    lambda p:p["sections"][0].update(curve_added=True),
    lambda p:p["segments"][0].update(end_primitive_id=999),
    lambda p:p["segments"][0].update(length=999),
])
def test_export_admission_requires_complete_fixed_evidence(change):
    payload=calculate_network_sections(terrain(),source(10.),sampling_mode="fixed").to_dict()
    change(payload)
    assert not section_result_publishable(payload)


def test_legacy_unconverged_payload_cannot_be_relabelled_publishable():
    payload={"status":"READY","converged":False,"publishable":True,"validation":{}}
    assert not section_result_publishable(payload)
    with pytest.raises(NetworkSectionCalculationError,match="采样模式"):
        calculate_network_sections(terrain(),source(),sampling_mode="unknown")
