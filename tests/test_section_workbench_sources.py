"""Source snapshots and analytical pipe profiles; no UI or Rhino is imported."""
from copy import deepcopy
import math

import numpy as np
import pytest

from 土石方计算.adapters.workbench_sources import import_workbench_project, import_plan_alignment
from 土石方计算.services.design_profiles import (
    DesignProfileError, normalize_design_profile, evaluate_profile, clip_design_profile,
    profile_spatial_length, prepare_pipe_layout, generate_cover_profile,
    apply_cover_preview,
    evaluate_pipe_axis,pipe_profile_circle,
)
from 土石方计算.services.network_alignment import NetworkAlignment, build_ip_alignment
from 土石方计算.models.terrain import TINModel


def line(length=10.):
    return NetworkAlignment([{"kind":"line","station_start":0.,"station_end":length,"length":length,
                              "start_xy":[0.,0.],"end_xy":[length,0.],"tangent_angle":0.}],[])


def nodes(kind="明渠-矩形",name="A",start=0.,end=10.):
    return [{"profile_row_id":name+str(s),"structure_type":kind,"name":name,"x":s,"y":0.,
             "station_MC":s,"bottom_elevation":100.+s*.01,"top_elevation":102.+s*.01,
             "structure_height":2.,"section_params":{"B":3.,"D":1.6}}
            for s in (start,end)]


def terrain(grade=0.,cross_grade=0.):
    points=np.array([[-1.,-20.,100.-grade-20*cross_grade],[21.,-20.,100.+21*grade-20*cross_grade],
                     [21.,20.,100.+21*grade+20*cross_grade],[-1.,20.,100.-grade+20*cross_grade]])
    return TINModel(points,np.array([[0,1,2],[0,2,3]]))


def test_import_keeps_missing_construction_and_actual_bottom_top_without_test_defaults():
    source={"water_profile_panel":{"calculated_nodes":nodes()}}
    before=deepcopy(source)
    result=import_workbench_project(source)
    assert source==before
    asset=result["networks"][0]["assets"][0]
    assert asset["section"]["inner_width"]==3.
    assert asset["construction"]=={}
    assert "section.wall_thickness_left" in asset["missing_fields"]
    assert evaluate_profile(asset,5.)==(100.05,pytest.approx(.01))
    assert asset["source_top_elevations"][0]["elevation"]==102.
    assert not result["networks"][0]["test_only"]


def test_formal_curves_keep_radius_and_true_chainage_and_reject_chord_station():
    points=[{"x":0.,"y":0.},{"x":10.,"y":0.,"turn_radius":2.},{"x":10.,"y":10.}]
    exact=build_ip_alignment(points)
    saved=[{**p,"station_MC":q["route_station"]} for p,q in zip(points,exact.ip_points)]
    imported=import_plan_alignment({"ip_points":saved})
    assert imported.elements[1]["kind"]=="arc"
    assert imported.elements[1]["radius"]==2.
    saved[-1]["station_MC"]=20.
    with pytest.raises(ValueError,match="弦长|桩号"):
        import_plan_alignment({"ip_points":saved})


def test_saved_dxf_plan_arc_is_not_refitted_as_ip_fillet():
    length=math.pi*5
    g={"start":[10.,0.],"end":[0.,10.],"center":[0.,0.],"radius":10.,
       "sweep_rad":math.pi/2,"clockwise":False,"start_chainage":0.,"end_chainage":length}
    result=import_plan_alignment({"plan_feature_points":[{"x":10.,"y":0.,"chainage":0.,"arc_geometry":g},
                                                        {"x":0.,"y":10.,"chainage":length}]})
    assert result.get_xy_at_station(length/2)==pytest.approx((math.sqrt(50),math.sqrt(50)))


def test_vertical_arc_exact_elevation_derivative_and_clipping():
    profile=normalize_design_profile({"reference":"pipe_axis","elements":[{"kind":"arc","station_start":0.,"station_end":6.,
        "center_station":0.,"center_elevation":100.,"radius":10.,"branch":-1}]})
    z,slope=evaluate_profile(profile,6.)
    assert z==92.
    assert slope==.75
    clipped=clip_design_profile(profile,2.,5.)
    assert clipped["elements"][0]["kind"]=="arc"
    assert profile_spatial_length(clipped)==pytest.approx(10*(math.asin(.5)-math.asin(.2)))
    with pytest.raises(DesignProfileError,match="禁止外推"):
        evaluate_profile(clipped,1.)


def test_profile_one_sided_slopes_and_invalid_vertical_radius_without_geometry():
    profile=normalize_design_profile([{"station":0.,"elevation":100.},{"station":5.,"elevation":101.},{"station":10.,"elevation":100.}])
    assert evaluate_profile(profile,5.,"left")==pytest.approx((101.,.2))
    assert evaluate_profile(profile,5.,"right")==pytest.approx((101.,-.2))
    with pytest.raises(DesignProfileError,match="弦线"):
        normalize_design_profile([{"chainage":0.,"elevation":0.,"vertical_curve_radius":10.},{"chainage":5.,"elevation":1.}])


def test_pressure_route_uses_actual_route_arc_and_merges_water_profile_duplicate():
    profile={"elements":[{"kind":"arc","station_start":0.,"station_end":10.,
                          "center_station":0.,"center_elevation":100.,"radius":20.,"branch":-1}]}
    project={"water_profile_panel":{"calculated_nodes":nodes("有压管道","P")},
             "pressure_pipe_manager_data":{"routes":{"r":{"display_name":"R","design_profile":profile}},
                  "pipes":{"P":{"name":"P","route_key":"r","start_mc":2.,"end_mc":8.,"D":1.6,
                                    "wall_thickness_m":.123,"ip_points":[{"x":0.,"y":0.,"chainage":0.},{"x":10.,"y":0.,"chainage":10.}]}}}}
    result=import_workbench_project(project)
    assert len(result["networks"])==1
    network=result["networks"][0]
    asset=network["assets"][0]
    assert network["alignment"].start_station==2.
    assert network["alignment"].end_station==8.
    assert asset["design_profile"]["elements"][0]["kind"]=="arc"
    assert asset["design_profile"]["reference"]=="pipe_axis"
    assert "wall_thickness" not in asset["section"]
    assert asset["source_water_hammer_wall_thickness_m"]==.123
    assert evaluate_profile(asset,5.)[0]==pytest.approx(100-math.sqrt(375))


@pytest.mark.parametrize("same_source", [True, False])
def test_profile_only_pressure_route_does_not_duplicate_hydraulic_segments(same_source):
    hydraulic_nodes = []
    for kind, name, start, end in (
        ("有压管道", "-", 0., 10.),
        ("定向钻", "陈家咀", 20., 30.),
        ("有压管道", "-", 40., 50.),
        ("定向钻", "干坝村", 60., 70.),
        ("有压管道", "-", 80., 90.),
    ):
        for row, in_out in zip(nodes(kind, name, start, end), ("进口", "出口")):
            row.update(flow_section="1", in_out=in_out)
            hydraulic_nodes.append(row)
    route = {
        "display_name": "流量段1 整线1",
        "channel_level": "分支管",
        "start_row_index": -1,
        "end_row_index": 9,
        "start_mc": 0.,
        "end_mc": 90.,
        "segment_identities": [
            "1::-::rows1-2", "1::陈家咀::rows3-4", "1::-::rows5-6",
            "1::干坝村::rows7-8", "1::-::rows9-10",
        ],
        "longitudinal_nodes": [
            {"chainage": 0., "elevation": 95.}, {"chainage": 90., "elevation": 94.},
        ],
    }
    if not same_source:
        route["segment_identities"][1] = "1::另一处定向钻::rows3-4"
    project = {
        "water_profile_panel": {
            "calculated_nodes": hydraulic_nodes,
            "project_settings": {"渠道名称": "透龙寺", "渠道级别": "分支管"},
        },
        "pressure_pipe_manager_data": {"routes": {"flow1-route1": route}},
    }
    original = deepcopy(project)
    result = import_workbench_project(project)
    assert project == original
    ordinary = [asset for network in result["networks"] if network["source_identity"] == "water_profile"
                for asset in network["assets"]]
    assert [(asset["station_start"], asset["station_end"]) for asset in ordinary] == [
        (0., 20.), (30., 60.), (70., 90.),
    ]
    assert all(asset["construction"]["burial_mode"] == ("actual_axis" if same_source else "cover_depth")
               for asset in ordinary)
    if same_source:
        for asset in ordinary:
            assert asset["axis_source"] == "water_profile_real_elevation"
            assert evaluate_profile(asset, asset["station_start"])[0] == pytest.approx(95 - asset["station_start"] / 90)
    assert [(row["name"], row["station_start"], row["station_end"]) for row in result["excluded"]] == [
        ("陈家咀", 20., 30.), ("干坝村", 60., 70.),
    ]
    standalone = [network for network in result["networks"]
                  if network["source_identity"] == "pressure_route:flow1-route1"]
    if same_source:
        assert not standalone
    else:
        draft, = standalone
        assert draft["alignment"] is None
        assert draft["assets"][0]["name"] == "流量段1 整线1"


@pytest.mark.parametrize("reference",["common_outer_bottom","inner_invert","pipe_axis"])
@pytest.mark.parametrize("manager,bucket",[("pressure_pipe_manager_data","pipes"),("siphon_manager_data","siphons")])
def test_special_manager_profile_keeps_declared_height_reference_and_true_elevation(manager,bucket,reference):
    profile={"reference":reference,"elements":[{"kind":"arc","station_start":0.,"station_end":10.,
        "center_station":0.,"center_elevation":100.,"radius":20.,"branch":-1}]}
    raw={"name":"P","start_mc":0.,"end_mc":10.,"design_profile":profile,
         "ip_points":[{"x":0.,"y":0.,"chainage":0.},{"x":10.,"y":0.,"chainage":10.}]}
    project={manager:{bucket:{"P":raw}}};before=deepcopy(project)
    result=import_workbench_project(project);asset=result["networks"][0]["assets"][0]
    assert project==before
    assert asset["design_profile"]["reference"]==reference
    assert asset["alignment"]["elevation_reference"]==reference
    assert asset["original_fields"]["design_profile"]==profile
    assert asset["design_profile"]["elements"][0]["kind"]=="arc"
    assert evaluate_profile(asset,5.)[0]==pytest.approx(100-math.sqrt(375))


def test_unknown_manager_height_reference_is_explicit_missing_draft_not_relabelled_axis():
    profile={"reference":"water_surface","elements":[{"kind":"line","station_start":0.,"station_end":10.,"z_start":100.,"slope":0.}]}
    raw={"start_mc":0.,"end_mc":10.,"design_profile":profile,
         "ip_points":[{"x":0.,"y":0.,"chainage":0.},{"x":10.,"y":0.,"chainage":10.}]}
    result=import_workbench_project({"pressure_pipe_manager_data":{"pipes":{"P":raw}}})
    asset=result["networks"][0]["assets"][0]
    assert "design_profile" not in asset and "design_profile" in asset["missing_fields"]
    assert asset["original_fields"]["design_profile"]==profile
    assert any(d["code"]=="invalid_profile_reference" and d["source_identity"]==asset["source_identity"] for d in result["diagnostics"])


@pytest.mark.parametrize("storage", ["route_only", "member_calculated", "member_just_imported"])
def test_inherit_disjoint_pressure_entities_on_both_sides_of_gravity_tunnel(storage):
    table = []
    for kind, label, start, end in (("有压管道", "-", 0, 10), ("隧洞-圆形", "穿山", 10, 20),
                                     ("有压管道", "-", 20, 30)):
        for row, role in zip(nodes(kind, label, start, end), ("进口", "出口")):
            row.update(flow_section="1", in_out=role)
            table.append(row)
    # Use the project's exact plan with shared structural boundary stations.
    panel = {"calculated_nodes": table, "plan_elements": line(30).elements,
             "project_settings": {"渠道名称": "试验工程", "渠道级别": "分支管"}}
    first, last = "1::-::rows1-2", "1::-::rows5-6"
    route = {"start_mc": 0., "end_mc": 30., "segment_identities": [first, last],
             "raw_profile_polyline": {"parts": [
                 {"vertices": [[30, 73], [20, 72]]}, {"vertices": [[0, 62], [10, 62]], "bulges": [.12, 0]}]},
             "longitudinal_nodes": [{"chainage": 0, "elevation": 0}, {"chainage": 30, "elevation": 0}],
             "profile_segments": [{"segment_identity": last, "source_kind": "non_tunnel_dxf",
                                   "longitudinal_nodes": [{"chainage": 20, "elevation": 0}, {"chainage": 30, "elevation": 0}]}]}
    manager = {"routes": {"flow1-route1": route}}
    if storage == "member_calculated":
        manager["pipes"] = {first: {"identity": first, "route_key": "flow1-route1", "start_mc": 0, "end_mc": 10}}
    elif storage == "member_just_imported":
        for field in ("segment_identities", "start_mc", "end_mc"):
            route.pop(field)
        manager["pipes"] = {first: {"route_key": "flow1-route1", "name": "-", "start_mc": None, "end_mc": None}}
    result = import_workbench_project({"water_profile_panel": panel, "pressure_pipe_manager_data": manager})
    assets = [a for network in result["networks"] for a in network["assets"]]
    first_pipe, last_pipe = sorted((a for a in assets if a["kind"] == "pipe"), key=lambda a: a["station_start"])
    assert first_pipe["design_profile"]["elements"][0]["kind"] == "arc"
    assert first_pipe["station_end"] == 10
    assert last_pipe["station_start"] == 20
    assert evaluate_profile(last_pipe, 25)[0] == pytest.approx(72.5)
    tunnel, = [a for a in assets if a["kind"] == "tunnel"]
    assert evaluate_profile(tunnel, 15)[0] == pytest.approx(100.15)


def test_refresh_water_pipe_choices_after_user_dxf_cover_or_new_water_profile():
    from 土石方计算.services.pipe_profile_sources import refresh_pipe_profile_choices
    def snapshot(z):
        project = {"pressure_pipe_manager_data": {"pipes": {"P": {
            "start_mc": 0, "end_mc": 10, "D": 1., "ip_points": [
                {"x": 0, "y": 0, "chainage": 0}, {"x": 10, "y": 0, "chainage": 10}],
            "design_profile": [{"station": 0, "elevation": z}, {"station": 10, "elevation": z}]}}}}
        return import_workbench_project(project)
    previous, fresh = snapshot(80), snapshot(75)
    old = previous["networks"][0]["assets"][0]
    target = fresh["networks"][0]["assets"][0]
    old["pipe_profile_choice"] = "quantity_dxf"
    old["profile_source_file"] = {"filename": "自定轴线.dxf"}
    refresh_pipe_profile_choices(fresh, previous)
    assert evaluate_profile(target, 5)[0] == 80
    assert evaluate_profile(target["water_profile_design_profile"], 5)[0] == 75
    assert target["profile_source_file"]["filename"] == "自定轴线.dxf"
    old["pipe_profile_choice"] = "cover_depth"
    old["construction"].update(burial_mode="cover_depth", cover_depth=.85)
    fresh = snapshot(68)
    refresh_pipe_profile_choices(fresh, previous)
    target = fresh["networks"][0]["assets"][0]
    assert target["construction"]["cover_depth"] == .85
    assert target["construction"]["burial_mode"] == "cover_depth"
    assert not target.get("design_profile")
    assert evaluate_profile(target["water_profile_design_profile"], 5)[0] == 68


def test_saved_project_inherits_multiple_siphons_by_object_and_keeps_snapshot():
    from 土石方计算.services.pipe_profile_sources import with_saved_water_axes

    rows = nodes("倒虹吸", "过河", 10, 20) + nodes("倒虹吸", "过渠", 30, 40)
    panel = {"calculated_nodes": rows}
    manager = {"siphons": {
        "S1": {"name": "过河", "diameter": 1., "longitudinal_nodes": [
            {"chainage": 0, "elevation": 32}, {"chainage": 10, "elevation": 31}]},
        "S2": {"name": "过渠", "diameter": 1., "longitudinal_nodes": [
            {"chainage": 30, "elevation": 93}, {"chainage": 40, "elevation": 94}]},
    }}
    saved = import_workbench_project({"merged_panel": panel})
    history = {"workbench": deepcopy(saved), "excavation_m3": 52}
    project = {"merged_panel": panel, "siphon_manager_data": manager, "earthwork_panel": {
        "kind": "section_workbench", "result_status": "READY", "workbench_inputs": saved, "last_result": history}}
    result = with_saved_water_axes(project)
    assert result is not project
    assert result["earthwork_panel"]["last_result"] is history
    assert project["earthwork_panel"]["result_status"] == "READY"
    assert result["earthwork_panel"]["result_status"] == "STALE"
    new = [a for network in result["earthwork_panel"]["workbench_inputs"]["networks"] for a in network["assets"]]
    assert [(a["name"], evaluate_profile(a, a["station_start"])[0]) for a in new] == [("过河", 32), ("过渠", 93)]
    assert all(not a.get("design_profile") for n in saved["networks"] for a in n["assets"])
    assert with_saved_water_axes(result) is result


def test_adjacent_same_name_siphons_use_their_saved_row_boundaries():
    rows = nodes("倒虹吸", "过沟", 0, 10) + nodes("倒虹吸", "过沟", 12, 22)
    for index, row in enumerate(rows):
        row.update(in_out=("进口", "出口")[index % 2], profile_row_id=f"siphon-row-{index}")
    siphons = {str(index): {"name": "过沟", "start_row_index": 2 * index, "end_row_index": 2 * index + 1,
                           "longitudinal_nodes": [{"chainage": 0, "elevation": 40 + index},
                                                  {"chainage": 10, "elevation": 40 + index}]}
               for index in (0, 1)}
    result = import_workbench_project({"water_profile_panel": {"calculated_nodes": rows},
                                      "siphon_manager_data": {"siphons": siphons}})
    assets = [a for n in result["networks"] for a in n["assets"]]
    assert [(a["station_start"], a["station_end"], evaluate_profile(a, a["station_start"])[0])
            for a in assets] == [(0, 10, 40), (12, 22, 41)]


def test_profile_parts_never_bridge_missing_pipe_interval_or_choose_overlapping_entities():
    from 土石方计算.services.pipe_profile_sources import clip_water_profile_parts

    first = {"vertices": [[0, 7], [15, 12]]}
    for station in (12, 16):
        raw = {"parts": [first, {"vertices": [[station, 12], [30, 13]]}]}
        with pytest.raises(DesignProfileError, match="缺段或重叠"):
            clip_water_profile_parts(raw, 0, 30, reference="pipe_axis")


def test_refresh_keeps_dxf_partition_gap_and_material_sources():
    from 土石方计算.services.pipe_profile_partitions import partition_piece
    from 土石方计算.services.pipe_profile_sources import refresh_pipe_profile_choices
    raw = {"name":"P","D":1.,"start_mc":0,"end_mc":30,"ip_points":[
        {"x":0,"y":0,"chainage":0},{"x":30,"y":0,"chainage":30}],
        "design_profile":[{"station":0,"elevation":81},{"station":30,"elevation":81}]}
    fresh = import_workbench_project({"pressure_pipe_manager_data":{"pipes":{"P":raw}}})
    history = deepcopy(fresh)
    net, = history["networks"]
    root, = net["assets"]
    net["assets"] = [partition_piece(root, 0, 10, "mapped"), partition_piece(root, 10, 20, "pending"),
                     partition_piece(root, 20, 30, "mapped")]
    for part in (net["assets"][0], net["assets"][2]):
        start,end=part["station_start"],part["station_end"]
        part.update(pipe_profile_choice="quantity_dxf", axis_source="user_input_real_elevation",
            design_profile=normalize_design_profile([{"station":start,"elevation":73},{"station":end,"elevation":73}],
                                                    reference="pipe_axis"))
    refresh_pipe_profile_choices(fresh, history)
    a,gap,b = fresh["networks"][0]["assets"]
    assert a["asset_id"] == net["assets"][0]["asset_id"]
    assert gap["pipe_profile_choice"] == "pending_gap" and not gap["enabled"] and not gap.get("design_profile")
    assert evaluate_profile(gap["water_profile_design_profile"], 15)[0] == 81
    assert evaluate_profile(a, 5)[0] == evaluate_profile(b, 25)[0] == 73


def test_single_pressure_object_reviews_existing_partial_water_profile_before_split_and_reopen():
    from 土石方计算.services.pipe_profile_sources import (
        adopt_water_profile_parts, refresh_pipe_profile_choices, water_profile_spans, with_saved_water_axes,
    )
    panel = {"calculated_nodes": nodes("有压管道", "P", 0, 30)}
    owner = {"name": "P", "route_key": "R", "start_mc": 0, "end_mc": 30, "D": 1.6,
             "ip_points": [{"x": 0, "y": 0, "chainage": 0}, {"x": 30, "y": 0, "chainage": 30}]}
    routes = {"R": {"raw_profile_polyline": {"parts": [
        {"vertices": [[0, 65], [10, 64]]}, {"vertices": [[20, 52], [30, 50]]}]}}}
    project = {"water_profile_panel": panel, "pressure_pipe_manager_data": {"routes": routes, "pipes": {"P": owner}}}
    fresh = import_workbench_project(project)
    network, = fresh["networks"]
    root, = network["assets"]
    assert root["enabled"] and not root.get("design_profile")
    assert water_profile_spans(root) == [(0, 10, "mapped"), (10, 20, "pending"), (20, 30, "mapped")]
    saved = deepcopy(fresh)
    saved["networks"][0]["assets"][0].pop("water_profile_parts")
    project["earthwork_panel"] = {"kind": "section_workbench", "workbench_inputs": saved, "result_status": "READY"}
    reopened = with_saved_water_axes(project)
    restored_root = reopened["earthwork_panel"]["workbench_inputs"]["networks"][0]["assets"][0]
    assert water_profile_spans(restored_root) == water_profile_spans(root)
    reviewed = adopt_water_profile_parts(fresh, network, root)
    assert len(network["assets"]) == 1
    left, hole, right = reviewed["networks"][0]["assets"]
    assert [left["pipe_profile_choice"], hole["pipe_profile_choice"], right["pipe_profile_choice"]] == [
        "water_profile", "pending_gap", "water_profile"]
    assert not hole["enabled"] and not hole.get("design_profile") and not hole.get("water_profile_design_profile")
    assert all(not part.get("water_profile_parts") for part in (left,hole,right))
    assert evaluate_profile(left, 5)[0] == 64.5
    assert evaluate_profile(right, 25)[0] == 51
    project["earthwork_panel"]["workbench_inputs"] = reviewed
    assert with_saved_water_axes(project) is project
    refresh_pipe_profile_choices(fresh, reviewed)
    left, hole, right = fresh["networks"][0]["assets"]
    assert evaluate_profile(left, 5)[0] == 64.5 and evaluate_profile(right, 25)[0] == 51
    assert not hole["enabled"] and not hole.get("water_profile_parts") and not hole.get("design_profile")


def test_siphon_missing_design_stays_editable_instead_of_water_level_axis():
    source={"water_profile_panel":{"calculated_nodes":nodes("倒虹吸","S")},
            "siphon_manager_data":{"siphons":{"S":{"name":"S","diameter":1.,"num_pipes":2,
                "plan_feature_points":[{"x":0.,"y":0.,"chainage":0.},{"x":10.,"y":0.,"chainage":10.}]}}}}
    result=import_workbench_project(source)
    assert len(result["networks"])==1
    asset=result["networks"][0]["assets"][0]
    assert asset["section"]["pipe_count"]==2
    assert "design_profile" in asset["missing_fields"]
    assert "design_profile" not in asset
    assert "section.pipe_spacing" in asset["missing_fields"]


def test_gate_and_tunnel_are_separate_editable_design_drafts():
    values=nodes()+[{"profile_row_id":"gate","name":"G","structure_type":"节制闸","x":20.,"y":0.,"station_MC":20.},
                    {"profile_row_id":"tun","name":"T","structure_type":"隧洞-圆形","x":30.,"y":0.,"station_MC":30.}]
    result=import_workbench_project({"water_profile_panel":{"calculated_nodes":values}})
    assert result["pits"]==[] and result["excluded"]==[]
    gate=next(a for n in result["networks"] for a in n["assets"] if a["kind"]=="gate")
    assert gate["source_type"]=="节制闸" and gate["section_type"]=="sluice_gate"
    assert gate["original_fields"]==values[2]
    assert gate["source_identity"]=="water_profile:gate"
    assert gate["gate_station"]==20. and "station_start" not in gate
    assert "gate_length" not in gate["construction"]
    assert gate["construction"]["gate_lining_multiplier"]==1.5
    tunnel=next(a for n in result["networks"] for a in n["assets"] if a["kind"]=="tunnel")
    assert tunnel["section_type"]=="circular_tunnel"
    assert "section.lining_thickness" in tunnel["missing_fields"]
    assert "station_range" in tunnel["missing_fields"]
    assert result["networks"][0]["alignment"].end_station==20.


def test_batch_workbook_imports_custom_and_named_gates_with_their_flow_sections(tmp_path):
    from openpyxl import Workbook
    from app_渠系计算前端.batch.schema import (
        COL_B, COL_BUILDING_NAME, COL_N, COL_Q, COL_SECTION_TYPE, COL_SEGMENT, COL_SLOPE, COL_V_MAX, COL_V_MIN,
        COL_X, COL_Y, INPUT_HEADERS,
    )
    from 土石方计算.services.batch_water_profile import calculate_batch_water_profile

    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["渠道名称", "试验渠道", "渠道级别", "支渠", "起始水位", 105., "起始桩号", 0., "加大流量", "2.7,4.2"])
    sheet.append(INPUT_HEADERS)
    for station, flow_section, name, structure, flow in (
        (0, 1, "上游明渠", "明渠-矩形", 2.),
        (10, 1, "上游明渠", "明渠-矩形", 2.),
        (20, 1, "", "进水闸", None),
        (25, 2, "过渡明渠", "明渠-矩形", 3.),
        (30, 2, "控制闸", "", 3.),
        (40, 2, "下游明渠", "明渠-矩形", 3.),
        (50, 2, "下游明渠", "明渠-矩形", 3.),
    ):
        row = [None] * len(INPUT_HEADERS)
        for column, value in {
            COL_X: station, COL_Y: 0., COL_SEGMENT: flow_section, COL_BUILDING_NAME: name,
            COL_SECTION_TYPE: structure, COL_Q: flow, COL_N: .014, COL_SLOPE: 3000., COL_B: 2.,
        }.items():
            row[column] = value
        if station == 20:
            row[COL_N], row[COL_SLOPE], row[COL_V_MIN], row[COL_V_MAX], row[COL_B] = .017, 4500., .2, 4., 2.5
        sheet.append(row)
    path = tmp_path / "渠道和闸.xlsx"
    workbook.save(path)

    project = calculate_batch_water_profile(path)
    inputs = import_workbench_project(project)
    assets = [asset for route in inputs["networks"] for asset in route["assets"]]
    by_name = {asset["name"]: asset for asset in assets}
    for name, station, flow, reference in (
        ("进水闸", 20., "1", "上游明渠"),
        ("控制闸", 30., "2", "过渡明渠"),
    ):
        gate = by_name[name]
        assert gate["section_type"] == "sluice_gate" and gate["source_type"] == name
        assert gate["gate_station"] == station and gate["flow_section"] == flow
        assert gate["gate_reference_asset_id"] == by_name[reference]["asset_id"]
    assert by_name["控制闸"]["gate_design_flow"] == 3.
    assert by_name["进水闸"]["gate_channel_inputs"] == pytest.approx({"flow": 2., "increase_percent": 35.,
        "roughness": .017, "slope_inverse": 4500., "minimum_velocity": .2, "maximum_velocity": 4., "bottom_width": 2.5})
    assert by_name["控制闸"]["gate_channel_inputs"]["increase_percent"] == pytest.approx(40.)


def test_gate_import_uses_explicit_structure_values_without_borrowing_another_flow_section():
    values = nodes()
    for node in values:
        node.update(flow_section="1", flow=2., slope_i=1/2500)
    values.append({"profile_row_id": "gate", "name": "进水闸", "structure_type": "进水闸", "x": 20., "y": 0.,
                   "station_MC": 20., "flow_section": "2.0", "gate_length": 3.2,
                   "section": {"inner_width": 2.7}, "section_params": {"inner_height": 1.5, "wall_thickness_left": .31},
                   "construction": {"gate_lining_multiplier": 1.8}, "transition_length": 7., "structure_height": 90.})
    project = {"water_profile_panel": {"calculated_nodes": values, "project_settings": {
        "设计流量列表": [2.], "加大流量列表": [2.4],
    }}}
    result = import_workbench_project(project)
    gate = next(asset for route in result["networks"] for asset in route["assets"] if asset["kind"] == "gate")
    assert gate["section"] == {"inner_width": 2.7, "inner_height": 1.5, "wall_thickness_left": .31}
    assert gate["construction"] == {"gate_length": 3.2, "gate_lining_multiplier": 1.8}
    assert gate["flow_section"] == "2" and gate["gate_channel_inputs"] == {"bottom_width": 2.7}
    assert "gate_design_flow" not in gate and "gate_reference_asset_id" not in gate


def test_gate_lining_uses_source_node_then_water_profile_settings_then_summary_defaults():
    from 土石方计算.services.workbench_identity import source_project_hash

    first_channel = nodes("明渠-矩形", "第一流量段明渠", 0., 10.)
    second_channel = nodes("明渠-矩形", "第二流量段明渠", 20., 30.)
    culvert = nodes("暗涵-矩形", "暗涵", 40., 50.)
    for node in (*second_channel, *culvert):
        node["flow_section"] = "2"
    for node in first_channel:
        node.update(flow_section="1", section={"base_thickness": .17, "wall_thickness_left": .21})
        node["section_params"]["wall_thickness_right"] = .23
    gate = {"profile_row_id": "gate", "structure_type": "分水闸", "name": "分水闸", "flow_section": "1",
            "station_MC": 10., "x": 10., "y": 0., "gate_length": 4.}
    panel = {"calculated_nodes": [*first_channel, gate, *second_channel, *culvert]}
    project = {"water_profile_panel": panel}

    def imported():
        return {asset["name"]: asset for network in import_workbench_project(project)["networks"]
                for asset in network["assets"]}

    initial = imported()
    assert initial["第二流量段明渠"]["water_profile_lining"]["base_thickness"] == .30
    assert initial["暗涵"]["water_profile_lining"]["base_thickness"] == .40
    before = source_project_hash(project)
    panel["extra_caches"] = {"custom_struct_thickness": {"rect_channel": {"wall_t": .27},
                                                            "rect_culvert": {"t0": .36, "t1": .31}}}
    assert source_project_hash(project) != before
    selected = imported()
    assert selected["第一流量段明渠"]["water_profile_lining"] == {"base_thickness": .17,
        "wall_thickness_left": .21, "wall_thickness_right": .23}
    assert selected["第二流量段明渠"]["water_profile_lining"]["wall_thickness_right"] == .27
    assert selected["暗涵"]["water_profile_lining"] == {"base_thickness": .36,
        "wall_thickness_left": .31, "wall_thickness_right": .31}
    assert selected["分水闸"]["gate_reference_asset_id"] == selected["第一流量段明渠"]["asset_id"]
    assert selected["分水闸"]["water_profile_lining"]["base_thickness"] == .27


@pytest.mark.parametrize("source_type",["闸基","独立基坑","基坑","box_foundation","boxfoundation","pit","rectangular_pit"])
def test_new_foundation_import_is_explicitly_excluded_even_when_dimensions_are_complete(source_type):
    original=nodes(source_type,"G",20.,24.)
    for row in original:
        row.update(length=4.,width=3.,bottom_elevation=99.,azimuth_degrees=37.,
                   construction={"test_only":True,"bedding_thickness":.15},custom_source={"drawing":"闸基详图"})
    project={"water_profile_panel":{"calculated_nodes":nodes()+original},"test_only":True}
    before=deepcopy(project)
    imported=import_workbench_project(project)
    assert project==before and imported["pits"]==[]
    gate=imported["excluded"][0]
    assert gate["source_type"]==source_type
    assert (gate["station_start"],gate["station_end"])==(20.,24.)
    assert gate["original_fields"]==original and "暂不计算" in gate["reason"]
    assert len(imported["networks"])==1
    assert all(asset["kind"]=="open_channel" for asset in imported["networks"][0]["assets"])
    assert not any(d["code"]=="missing_pit_parameter" for d in imported["diagnostics"])


@pytest.mark.parametrize("manager,bucket",[("pressure_pipe_manager_data","pipes"),("siphon_manager_data","siphons")])
def test_foundation_manager_record_retains_original_fields_in_excluded(manager,bucket):
    raw={"name":"原闸基","structure_type":"box_foundation","start_mc":20.,"end_mc":24.,
         "section":{"foundation_width":3.,"foundation_height":1.},"source":{"legacy_asset_id":"source-0013"}}
    project={"water_profile_panel":{"calculated_nodes":nodes()},manager:{bucket:{"G":raw}}}
    original=deepcopy(project)
    imported=import_workbench_project(project)
    assert project==original and imported["pits"]==[]
    gate=imported["excluded"][0]
    assert gate["original_fields"]==raw and "暂不计算" in gate["reason"]
    assert len(imported["networks"])==1 and imported["networks"][0]["assets"][0]["kind"]=="open_channel"


def test_raw_bulge_profile_preserves_curve_and_rejects_height_jump():
    theta=math.asin(.6)
    profile=normalize_design_profile({"vertices":[[0.,90.],[6.,92.]],"bulges":[math.tan(theta/4)]})
    assert profile["elements"][0]["kind"]=="arc"
    assert evaluate_profile(profile,3.)[0]==pytest.approx(100-math.sqrt(91))
    with pytest.raises(DesignProfileError,match="跳跃"):
        normalize_design_profile({"elements":[{"kind":"line","station_start":0,"station_end":5,"z_start":0,"slope":0},
                                             {"kind":"line","station_start":5,"station_end":10,"z_start":1,"slope":0}]})


def test_unequal_pipes_layout_and_cross_slope_cover_use_each_actual_ground():
    pipes=[{"outer_diameter":2.},{"outer_diameter":1.}]
    preview=generate_cover_profile(terrain(cross_grade=.5),line(),pipes,spacing=.5,cover_depth=3.,sample_step=5.)
    assert preview["valid"] and not preview["confirmed"]
    assert preview["design_profile"]["reference"]=="common_outer_bottom"
    row=preview["samples"][0]
    assert len({p["ground_elevation"] for p in row["pipes"]})==2
    assert row["pipes"][0]["outer_bottom"]==row["pipes"][1]["outer_bottom"]
    assert row["pipes"][0]["axis_elevation"]!=row["pipes"][1]["axis_elevation"]
    assert min(p["actual_cover"] for p in row["pipes"])==pytest.approx(3.)


def test_slope_cover_corrects_vertical_ellipse_instead_of_using_half_diameter():
    preview=generate_cover_profile(terrain(grade=.2),line(),[{"outer_diameter":2.}],cover_depth=3.,sample_step=5.)
    for row in preview["samples"]:
        pipe=row["pipes"][0]
        assert pipe["outer_top"]-pipe["outer_bottom"]==pytest.approx(2*math.hypot(1,.2))
        assert pipe["actual_cover"]==pytest.approx(3.)


def test_depth_jump_and_incomplete_pipe_dimensions_are_explicit():
    preview=generate_cover_profile(terrain(),line(),[{"outer_diameter":1.}],cover_segments=[
        {"station_start":0,"station_end":5,"cover_depth":3},{"station_start":5,"station_end":10,"cover_depth":4}])
    assert not preview["valid"] and preview["design_profile"] is None
    assert preview["diagnostics"][0]["code"]=="cover_depth_jump"
    with pytest.raises(DesignProfileError,match="尺寸关系"):
        prepare_pipe_layout([{"outer_diameter":2,"inner_diameter":1.5,"wall_thickness":.2}])


def test_arc_interior_nodes_and_json_roundtrip_keep_exact_profile():
    import json
    values=[{"chainage":0.,"elevation":90.,"vertical_curve_radius":10.,"turn_type":"ARC",
             "arc_center_s":0.,"arc_center_z":100.,"arc_end_chainage":6.},
            {"chainage":3.,"elevation":100-math.sqrt(91)},
            {"chainage":6.,"elevation":92.}]
    profile=normalize_design_profile(values,reference="pipe_axis")
    restored=normalize_design_profile(json.loads(json.dumps(profile)))
    assert len(restored["elements"])==1
    assert evaluate_profile(restored,4.)==pytest.approx((100-math.sqrt(84),4/math.sqrt(84)))


def test_cover_application_requires_confirmation_and_preserves_actual_axis():
    actual=normalize_design_profile([{"station":0.,"elevation":95.},{"station":10.,"elevation":95.}],reference="pipe_axis")
    asset={"design_profile":actual,"section":{},"construction":{},"missing_fields":["design_profile"]}
    preview=generate_cover_profile(terrain(),line(),[{"outer_diameter":1.}])
    with pytest.raises(DesignProfileError,match="确认"):
        apply_cover_preview(asset,preview)
    result=apply_cover_preview(asset,preview,confirmed=True)
    assert asset["design_profile"]["reference"]=="pipe_axis"
    assert result["original_design_profile"]==actual
    assert result["design_profile"]["reference"]=="common_outer_bottom"
    assert result["construction"]["axis_confirmed"]


def test_saved_route_without_child_configs_is_a_missing_dimension_draft():
    result=import_workbench_project({"pressure_pipe_manager_data":{"routes":{"R":{
        "display_name":"R","start_mc":0.,"end_mc":10.,"longitudinal_nodes":[
            {"chainage":0.,"elevation":95.},{"chainage":10.,"elevation":95.}]}}}})
    assert len(result["networks"])==1
    assert result["networks"][0]["alignment"] is None
    asset=result["networks"][0]["assets"][0]
    assert evaluate_profile(asset,5.)==(95.,0.)
    assert "section.outer_diameter" in asset["missing_fields"]


def test_example_siphon_profile_remains_test_marked_when_imported():
    result=import_workbench_project({"siphon_manager_data":{"siphons":{"S":{
        "longitudinal_is_example":True,"plan_feature_points":[{"x":0.,"y":0.,"chainage":0.},{"x":10.,"y":0.,"chainage":10.}],
        "longitudinal_nodes":[{"chainage":0.,"elevation":95.},{"chainage":10.,"elevation":95.}]}}}})
    assert result["networks"][0]["test_only"]


def test_cover_preview_retains_real_small_valley_between_coarse_stations():
    points=np.array([[0.,-10.,100.],[5.,-10.,99.],[10.,-10.,100.],
                     [0.,10.,100.],[5.,10.,99.],[10.,10.,100.]])
    tin=TINModel(points,np.array([[0,1,4],[0,4,3],[1,2,5],[1,5,4]]))
    preview=generate_cover_profile(tin,line(),[{"outer_diameter":1.}],sample_step=20.)
    middle=next(row for row in preview["samples"] if row["station"]==pytest.approx(5.))
    assert middle["pipes"][0]["actual_cover"]>=3.-1e-6
    assert any(e["station_end"]==pytest.approx(5.) for e in preview["design_profile"]["elements"])


def test_circular_pipe_footprint_cover_is_conservative_between_actual_face_breaks():
    from 土石方计算.core.tin_interpolator import TINInterpolator
    length=math.pi*5
    alignment=NetworkAlignment([{"kind":"arc","station_start":0.,"station_end":length,"length":length,
        "center_xy":[0.,0.],"radius":10.,"start_angle":0.,"sweep_angle":math.pi/2,
        "start_xy":[10.,0.],"end_xy":[0.,10.]}],[])
    tin=terrain(grade=.2,cross_grade=.1)
    preview=generate_cover_profile(tin,alignment,[{"outer_diameter":1.}],sample_step=20.)
    interp=TINInterpolator(tin)
    for s in np.linspace(0,length,201):
        z,slope=evaluate_profile(preview["design_profile"],s)
        x,y=alignment.get_xy_at_station(s)
        assert interp.query(x,y)-z-math.hypot(1,slope)>=3.-1e-6


def test_cover_preview_never_bridges_a_terrain_hole_between_valid_endpoints():
    points=np.array([[0.,-5.,100.],[2.,-5.,100.],[2.,5.,100.],[0.,5.,100.],
                     [3.,-5.,100.],[10.,-5.,100.],[10.,5.,100.],[3.,5.,100.]])
    tin=TINModel(points,np.array([[0,1,2],[0,2,3],[4,5,6],[4,6,7]]))
    with pytest.raises(DesignProfileError,match="缺测地形"):
        generate_cover_profile(tin,line(),[{"outer_diameter":1.}],sample_step=20.)


def test_missing_coordinate_and_station_import_as_draft_instead_of_dropping_all_sources():
    values=nodes()
    values[0]["x"]=None
    values[0]["station_MC"]=""
    result=import_workbench_project({"water_profile_panel":{"nodes":values}})
    assert result["networks"][0]["alignment"] is None
    asset=result["networks"][0]["assets"][0]
    assert "station_range" in asset["missing_fields"]
    assert "alignment" in asset["missing_fields"]


@pytest.mark.parametrize("branch",[-1,1])
def test_unequal_pipe_true_vertical_arc_uses_concentric_support_circle(branch):
    support=normalize_design_profile({"reference":"common_outer_bottom","elements":[{
        "kind":"arc","station_start":0.,"station_end":6.,"center_station":0.,
        "center_elevation":100.,"radius":10.,"branch":branch}]})
    for radius in (.5,1.5):
        z,slope=evaluate_pipe_axis(support,radius,.5,4.)
        axis_radius=10.+branch*radius
        assert z==pytest.approx(100+branch*math.sqrt(axis_radius**2-16))
        assert slope==pytest.approx(-branch*4/math.sqrt(axis_radius**2-16))
        circle=pipe_profile_circle(support,radius,.5,4.)
        assert circle["support_radius"]==10.
        # An independent meridian slice at the outer-bottom normal q=-r.
        bottom=100+branch*math.sqrt((circle["radius"]-branch*radius)**2-16)
        assert bottom==pytest.approx(evaluate_profile(support,4.)[0])


def test_first_pipe_real_arc_and_straight_unequal_pipe_offsets_keep_correct_datum():
    axis=normalize_design_profile({"reference":"pipe_axis","elements":[{
        "kind":"arc","station_start":0.,"station_end":6.,"center_station":0.,
        "center_elevation":100.,"radius":10.,"branch":-1}]})
    circle=pipe_profile_circle(axis,2.,1.,4.)
    assert circle["radius"]==9. and circle["support_radius"]==11.
    assert evaluate_pipe_axis(axis,2.,1.,4.)[0]==pytest.approx(100-math.sqrt(65))
    straight=normalize_design_profile([{"station":0.,"elevation":100.},{"station":10.,"elevation":105.}],reference="pipe_axis")
    assert pipe_profile_circle(straight,2.,1.,4.) is None
    assert evaluate_pipe_axis(straight,2.,1.,4.)==pytest.approx((102+math.hypot(1.,.5),.5))


def test_integrated_true_bend_material_outline_and_common_bottom_use_concentric_arcs():
    from 土石方计算.services.section_geometry import section_structure
    profile=normalize_design_profile({"reference":"pipe_axis","elements":[{
        "kind":"arc","station_start":0.,"station_end":6.,"center_station":0.,
        "center_elevation":100.,"radius":10.,"branch":-1}]})
    asset={"section_type":"circular_siphon","kind":"siphon","design_profile":profile,
           "section":{"pipe_spacing":.4,"material":"steel","pipes":[
               {"inner_diameter":1.6,"outer_diameter":2.,"wall_thickness":.2},
               {"inner_diameter":3.6,"outer_diameter":4.,"wall_thickness":.2}]}}
    z,slope=evaluate_profile(profile,4.)
    section=section_structure(asset,elevation=z,slope=slope,station=4.,arc_segments=256)
    support=100-math.sqrt(11**2-4**2)
    assert section["outer"].bounds[1]==pytest.approx(support)
    assert section["support_elevation"]==pytest.approx(support)
    assert section["pipe_centers"][1][1]==pytest.approx(100-math.sqrt(9**2-4**2))
    assert section["outer"].bounds[3]==pytest.approx(100-math.sqrt(7**2-4**2))
    assert section["materials"]["concrete"].is_empty
    # Local straight-pipe ellipses give a different crown for this real bend.
    assert abs(section["outer"].bounds[3]-(section["pipe_centers"][1][1]+2*math.hypot(1.,slope)))>.02


def test_circular_culvert_inner_invert_straight_uses_true_clear_diameter_and_keeps_source():
    from 土石方计算.services.design_profiles import pipe_axis_profile,profile_spatial_length
    profile=normalize_design_profile([{"station":100.,"elevation":8.},{"station":110.,"elevation":13.}],reference="inner_invert")
    asset={"section_type":"circular_culvert","design_profile":profile,"section":{"pipes":[
        {"inner_diameter":1.6,"outer_diameter":2.,"wall_thickness":.15,"lining_thickness":.05},
        {"inner_diameter":3.6,"outer_diameter":4.,"wall_thickness":.2}]}}
    before=deepcopy(asset);factor=math.hypot(1.,.5)
    assert evaluate_pipe_axis(asset,1.,1.,104.)==pytest.approx((10+.8*factor,.5))
    assert evaluate_pipe_axis(asset,2.,1.,104.)==pytest.approx((10+1.8*factor,.5))
    derived=pipe_axis_profile(asset,2.,1.)
    assert derived["reference"]=="pipe_axis" and derived["source_reference"]=="inner_invert"
    assert profile_spatial_length(derived)==pytest.approx(10*factor)
    assert asset==before and evaluate_profile(asset,104.)[0]==10.


@pytest.mark.parametrize("branch",[-1,1])
def test_circular_culvert_true_inner_invert_arc_preserves_concentric_net_bottom_outer_bottom_and_length(branch):
    from 土石方计算.services.design_profiles import pipe_axis_profile,profile_spatial_length
    profile=normalize_design_profile({"reference":"inner_invert","elements":[{
        "kind":"arc","station_start":0.,"station_end":6.,"center_station":0.,"center_elevation":100.,"radius":20.,"branch":branch}]})
    asset={"design_profile":profile,"section":{"pipes":[{"inner_diameter":1.6,"outer_diameter":2.,"wall_thickness":.2}]}}
    before=deepcopy(asset);station=4.;support=20.+branch*(.8-1.)
    for radius in (1.,2.):
        circle=pipe_profile_circle(asset,radius,1.,station);axis=20.+branch*(.8+radius-1.)
        assert circle["radius"]==pytest.approx(axis) and circle["support_radius"]==pytest.approx(support)
        z,slope=evaluate_pipe_axis(asset,radius,1.,station)
        assert z==pytest.approx(100+branch*math.sqrt(axis**2-station**2))
        assert slope==pytest.approx(-branch*station/math.sqrt(axis**2-station**2))
        bottom=100+branch*math.sqrt((axis-branch*radius)**2-station**2)
        assert bottom==pytest.approx(100+branch*math.sqrt(support**2-station**2))
        derived=pipe_axis_profile(asset,radius,1.)
        assert derived["elements"][0]["kind"]=="arc"
        assert profile_spatial_length(derived)==pytest.approx(axis*math.asin(6./axis))
    first_axis=20.+branch*.8
    net_bottom=100+branch*math.sqrt((first_axis-branch*.8)**2-station**2)
    assert net_bottom==pytest.approx(evaluate_profile(asset,station)[0])
    assert asset==before


def test_inner_invert_radius_can_derive_only_from_declared_wall_lining_or_explicit_clear_radius():
    from 土石方计算.services.design_profiles import pipe_axis_profile
    profile=normalize_design_profile([{"station":0.,"elevation":0.},{"station":10.,"elevation":0.}],reference="inner_invert")
    asset={"design_profile":profile,"section":{"outer_diameter":2.,"wall_thickness":.15,"lining_thickness":.05}}
    assert evaluate_pipe_axis(asset,1.,1.,3.)==(pytest.approx(.8),0.)
    assert evaluate_pipe_axis(profile,1.,1.,3.,first_inner_radius=.8)==pytest.approx((.8,0.))
    with pytest.raises(DesignProfileError,match="真实净内径"):evaluate_pipe_axis(profile,1.,1.,3.)
    with pytest.raises(DesignProfileError,match="不一致"):
        pipe_axis_profile({"design_profile":profile,"section":{"inner_diameter":1.8,"wall_thickness":.2}},1.,1.)
