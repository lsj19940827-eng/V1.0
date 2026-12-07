"""Keep real quantities and explicit pending ranges through the normal entry."""
from copy import deepcopy
import json

import ezdxf
import numpy as np
import pytest

from test_section_workbench_ui import inputs, terrain_file, ui, wait_for
from 土石方计算.io.section_exporter import export_section_result
from 土石方计算.models.terrain import TINModel
from 土石方计算.services.design_profiles import normalize_design_profile
from 土石方计算.services.network_alignment import NetworkAlignment
from 土石方计算.services.pipe_axis_continuity import calculate_checked_workbench
from 土石方计算.services.section_geometry import section_structure
from 土石方计算.services.workbench_identity import result_contract_is_current


def terrain():
    points=np.array([[-30.,-30.,10.],[30.,-30.,10.],[30.,30.,10.],[-30.,30.,10.]])
    return TINModel(points,np.array([[0,1,2],[0,2,3]]))


def add_route(source, identifier, *, x=0., pipe=False):
    route=inputs(pipe)["networks"][0]
    route.update(network_id=identifier,name=identifier)
    route["alignment"]=NetworkAlignment([{"kind":"line","station_start":100.,"station_end":110.,
        "length":10.,"start_xy":[x,0.],"end_xy":[x+10.,0.],"tangent_angle":0.}],[],start_station=100.)
    asset=route["assets"][0]
    asset.update(asset_id=identifier,name=identifier)
    source["networks"].append(route)
    return asset


def add_exposed_tunnel(source, identifier, *, x=0.):
    asset=add_route(source,identifier,x=x)
    asset.update(kind="tunnel",section_type="arch_tunnel",
        section={"inner_width":2.,"inner_height":2.,"wall_height":1.,"arch_angle_degrees":180.,
                 "base_thickness":.4,"lining_thickness":.4,"shotcrete_thickness":.1},
        construction={"target_mode":"restore_terrain","excavation_clearance":.1})
    return asset


def tunnel_terrain(heights, *, x_origin=0.):
    points=np.array([(x_origin+x,y,z) for x,z in heights for y in (-10.,10.)])
    faces=[face for i in range(0,len(points)-2,2) for face in ((i,i+2,i+3),(i,i+3,i+1))]
    return TINModel(points,np.array(faces))


@pytest.mark.parametrize("missing_strip", [False, True])
def test_fast_tunnel_probe_matches_exact_on_ground_breaks_and_gaps(monkeypatch, missing_strip):
    from 土石方计算.services.tunnel_exposure import _StraightTunnelProbe, find_tunnel_exposure
    from 土石方计算.services.workbench_calculator import DEFAULT_ACCURACY, prepare_workbench_inputs

    source = dict(networks=[], pits=[], excluded=[])
    x_origin = 543210.
    asset = add_exposed_tunnel(source, "窄槽试验洞", x=x_origin)
    outline = section_structure(asset, elevation=8., slope=0.)["tunnel_excavation_outline"]
    offsets = sorted({round(u, 9) for u, z in outline.exterior.coords if z > outline.bounds[3]-.1})
    first, last = max(zip(offsets, offsets[1:]), key=lambda pair: pair[1]-pair[0])
    middle, width = (first+last)/2, (last-first)/5
    # A terrain break between adjacent outline vertices is lower than the roof.
    # Values at the contour vertices themselves miss this narrow transverse dip.
    xs = [-2., 2., 4., 4.8, 5.2, 6., 8., 12.]
    us = [-10., middle-width, middle, middle+width, 10.]
    ground = outline.bounds[3]
    points = [(x_origin+x, -u, ground+1. if x not in (4.8, 5.2) or u != middle else ground-.2)
              for x in xs for u in us]
    stride = len(us)
    faces = []
    for i in range(len(xs)-1):
        for j in range(stride-1):
            if missing_strip and i == 2 and j == 1:
                continue
            a = i*stride+j
            faces.extend(((a, a+stride, a+stride+1), (a, a+stride+1, a+1)))
    tin = TINModel(np.asarray(points), np.asarray(faces))
    _, network, _ = prepare_workbench_inputs(tin, source)
    settings = {**DEFAULT_ACCURACY, "profile_step": 5.}
    counts = {True: 0, False: 0, None: 0}
    original_status = _StraightTunnelProbe.status

    def counted_status(*args, **kwargs):
        result = original_status(*args, **kwargs)
        counts[result] += 1
        return result

    monkeypatch.setattr(_StraightTunnelProbe, "status", counted_status)
    accelerated = find_tunnel_exposure(tin, network, settings)
    monkeypatch.setattr(_StraightTunnelProbe, "faces", lambda *args: None)
    exact = find_tunnel_exposure(tin, network, settings)

    assert accelerated == exact
    pending, = accelerated
    assert pending["station_start"] < 105. < pending["station_end"]
    assert counts[True] and counts[False]
    if missing_strip:
        assert counts[None]


def test_tunnel_retains_buried_sections_on_both_sides_of_exposure(tmp_path):
    from openpyxl import load_workbook

    source=inputs()
    source["networks"].clear()
    x_origin=543210.
    slope=.1
    asset=add_exposed_tunnel(source,"局部露顶洞",x=x_origin)
    asset["design_profile"]=normalize_design_profile([
        {"station":100.,"elevation":8.},{"station":110.,"elevation":8.+10.*slope},
    ],reference="inner_invert")
    asset["section"]["quantity_rules"]=[
        {"id":"anchor_design","name":"洞身锚杆","material":"钢筋","unit":"count",
         "quantity":12,"station":102.,"scope_category":"anchors"},
        {"id":"grout_design","name":"全洞回填灌浆","material":"水泥浆","unit":"m2",
         "quantity":18,"scope_category":"backfill_grouting"},
    ]
    crown=section_structure(asset,elevation=8.,slope=slope)["tunnel_excavation_outline"].bounds[3]
    elevations=[(-1.,-1.),(0.,-1.),(2.,1.),(4.,1.),(5.,-1.),(6.,1.),(9.,1.),(10.,-1.),(11.,-1.)]
    ground=tunnel_terrain([(x,crown+slope*x+z) for x,z in elevations],x_origin=x_origin)
    high_ground=tunnel_terrain([(x,crown+slope*x+1.) for x in (-1.,11.)],x_origin=x_origin)
    settings={"accuracy":{"profile_step":10.},"allow_partial_scope":True}

    _,full=calculate_checked_workbench(high_ground,source,**settings)
    _,result=calculate_checked_workbench(ground,source,**settings)
    from 土石方计算.services.workbench_calculator import query_workbench_section
    for section_inputs in (source, result["inputs"]["workbench"]):
        cut = query_workbench_section(ground, section_inputs, asset["asset_id"], 105.125, "left")
        assert cut["skipped"] and cut["skip_code"] == "tunnel_exposed"
        assert cut["review_section"]["station"] == 105.125 and cut["review_section"]["side"] == "left"
        assert cut["review_section"]["ground_points"] and cut["review_section"]["tunnel_outlines"]

    # The portals cross at K101 and K109.5, and a separate TIN dip crosses at K104.5/K105.5.
    # Neither failed endpoints nor the sparse ten-metre spacing should hide
    # the usable portions or leave an integration cell spanning the interior dip.
    pending=result["calculation_deferred_assets"]
    assert [row["code"] for row in pending]==["tunnel_exposed"]*3
    expected_pending=[(100.,101.),(104.5,105.5),(109.5,110.)]
    for row,expected in zip(pending,expected_pending,strict=True):
        assert row["name"]=="局部露顶洞"
        assert (row["station_start"],row["station_end"])==pytest.approx(expected,abs=.01)
        assert row["length_m"]==pytest.approx(row["station_end"]-row["station_start"],abs=1e-6)
        witness = row["review_section"]
        assert witness["tunnel_outlines"] and witness["ground_points"]
        assert row["station_start"] < witness["station"] < row["station_end"]
    segments=sorted((row["station_start"],row["station_end"]) for row in result["segments"])
    assert sum(end-start for start,end in segments)==pytest.approx(7.5,abs=.04)
    assert any(end<=104.51 for _,end in segments)
    assert any(start>=105.49 for start,_ in segments)
    assert all(start>=100.99 and end<=109.51 and (end<=104.51 or start>=105.49) for start,end in segments)
    stations=[row["station"] for row in result["sections"]]
    assert all(100.99<=k<=109.51 and (k<=104.51 or k>=105.49) for k in stations)
    assert result["excavation_volume"]==pytest.approx(full["excavation_volume"]*.75,rel=.006)
    anchor,=[row for row in result["quantity_items"] if row["component_id"]=="anchor_design"]
    assert (anchor["station_start"],anchor["station_end"],anchor["quantity"])==(102.,102.,12.)
    assert not any(row["component_id"]=="grout_design" for row in result["quantity_items"])
    grout_issue,=[row for row in result["quantity_scope_issues"] if "全洞回填灌浆" in row["message"]]
    assert (grout_issue["station_start"],grout_issue["station_end"],grout_issue["status"])==(100.,110.,"pending")
    assert not result["quantity_scope_complete"]
    assert result_contract_is_current(result)
    assert "calculation_deferred" not in asset and asset["station_start"]==100. and asset["station_end"]==110.
    tampered=deepcopy(result)
    tampered["calculation_deferred_assets"][1]["station_start"]+=.1
    assert not result_contract_is_current(tampered)

    adopted=deepcopy(result["inputs"]["workbench"])
    _,rechecked=calculate_checked_workbench(high_ground,adopted,**settings)
    assert not rechecked.get("calculation_deferred_assets")
    assert rechecked["excavation_volume"]==pytest.approx(full["excavation_volume"])
    grout,=[row for row in rechecked["quantity_items"] if row["component_id"]=="grout_design"]
    assert grout["quantity"]==18.

    path=tmp_path/"局部露顶待计.xlsx"
    export_section_result(result,path)
    workbook=load_workbook(path,read_only=True,data_only=True)
    try:
        header, *rows, total = workbook["待计区段"].values
        assert header[2:5] == ("起桩（m）", "终桩（m）", "长度（m）")
        for row in workbook["待计区段"].iter_rows(min_row=2, max_row=len(rows)+1, min_col=3, max_col=5):
            assert all(cell.number_format.endswith(".000") for cell in row)
        assert total[0] == "合计" and total[4] == pytest.approx(sum(row[4] for row in rows))
        for row,expected in zip(rows,expected_pending,strict=True):
            assert row[1]=="局部露顶洞"
            assert row[2:4]==pytest.approx(expected,abs=.01)
            assert row[4]==pytest.approx(expected[1]-expected[0],abs=.02)
    finally:
        workbook.close()

    drawing=tmp_path/"局部露顶施工断面.dxf"
    export_section_result(result,drawing,drawing_options={"all_sections":True})
    audit=json.loads(drawing.with_suffix(".dxf.audit.json").read_text(encoding="utf8"))
    assert audit["calculation_deferred_assets"]==pending
    assert sorted(row["station"] for row in audit["sections"])==sorted(stations)
    assert not ezdxf.readfile(drawing).audit().errors


def test_tunnel_exposure_is_batched_and_partial_quantities_are_bound_to_saved_scope(tmp_path):
    source=inputs()
    assets=[add_exposed_tunnel(source,name) for name in ("洞一","洞二")]
    with pytest.raises(ValueError,match="开挖轮廓穿出原地面"):
        calculate_checked_workbench(terrain(),source)
    progress=[]
    _,result=calculate_checked_workbench(terrain(),source,allow_partial_scope=True,
        progress=lambda *args:progress.append(args))
    assert [row["asset_id"] for row in result["rows"]]==["A"]
    assert all("calculation_deferred" not in asset for asset in assets)
    pending=result["calculation_deferred_assets"]
    assert [(row["route_id"],row["station_start"],row["station_end"],row["code"]) for row in pending] == [
        ("洞一",100.,110.,"tunnel_exposed"),("洞二",100.,110.,"tunnel_exposed")]
    assert len([event for event in progress if event[0]=="tunnel_exposure"])==len(assets)
    assert result["calculation_scope"]=="partial_assets" and not result["quantity_scope_complete"]
    assert result_contract_is_current(result)
    tampered={**result,"calculation_scope":"included_assets","calculation_deferred_assets":[]}
    assert not result_contract_is_current(tampered)
    target=tmp_path/"结果.csv"
    export_section_result(result,target)
    saved=target.read_text(encoding="utf-8-sig")
    assert all(text in saved for text in ("部分计量","本次已计合计","洞一","洞二","穿出原地面"))
    assert "全线合计" not in saved
    envelope=tmp_path/"外包络.dxf"
    export_section_result(result,envelope,drawing_options={"envelopes_only":True})
    metadata=json.loads(envelope.with_suffix(".dxf.audit.json").read_text(encoding="utf8"))
    assert metadata["deferred_asset_count"]==2 and metadata["calculation_deferred_assets"]==pending
    document=ezdxf.readfile(envelope)
    scope=document.rootdict["QX_SECTION_EVIDENCE"]["CALCULATION_SCOPE"]
    assert json.loads("".join(tag.value for tag in scope.tags))["calculation_deferred_assets"]==pending
    assert all(entity.dxftype()=="LWPOLYLINE" for entity in document.modelspace())


def test_entirely_exposed_tunnel_exports_pending_span_without_measured_sections(tmp_path):
    from openpyxl import load_workbook

    source=inputs()
    source["networks"].clear()
    add_exposed_tunnel(source,"露顶洞")
    _,result=calculate_checked_workbench(terrain(),source,allow_partial_scope=True)
    assert not result["sections"] and not result["segments"] and not result["quantity_scope_complete"]
    row,=result["calculation_deferred_assets"]
    assert (row["name"],row["station_start"],row["station_end"],row["length_m"])==("露顶洞",100.,110.,10.)
    assert result_contract_is_current(result)
    path=tmp_path/"全段待计.xlsx"
    export_section_result(result,path)
    workbook=load_workbook(path,read_only=True,data_only=True)
    try:
        _, pending, total = workbook["待计区段"].values
        assert pending[1:5]==("露顶洞",100.,110.,10.)
        assert total[0] == "合计" and total[4] == 10.
    finally:
        workbook.close()


def test_missing_actual_workface_and_construction_do_not_replace_terrain_or_mutate_selection():
    source=inputs()
    add_route(source,"无地形",x=70.)
    incomplete=add_route(source,"缺参数")
    incomplete["construction"].pop("working_space_left")
    clipped=terrain()
    clipped.import_report={"corridor_preparation":{"half_width_m":150}}
    _,result=calculate_checked_workbench(clipped,source,allow_partial_scope=True)
    pending={row["asset_id"]:row["code"] for row in result["calculation_deferred_assets"]}
    assert pending=={"无地形":"section_terrain_unavailable","缺参数":"missing_construction"}
    reason=next(row["reason"] for row in result["calculation_deferred_assets"] if row["asset_id"]=="无地形")
    assert "当前计算地形范围不足" in reason and "原始测区" not in reason
    assert all(asset.get("enabled",True) for route in result["inputs"]["workbench"]["networks"] for asset in route["assets"])
    assert {row["asset_id"] for row in result["segments"]}=={"A"}
    adopted=deepcopy(result["inputs"]["workbench"])
    for route in adopted["networks"]:
        route["alignment"]=source["networks"][0]["alignment"]
        route["assets"][0]["construction"]["working_space_left"]=.2
    _,following=calculate_checked_workbench(terrain(),adopted,allow_partial_scope=True)
    assert not following.get("calculation_deferred_assets")
    assert {row["asset_id"] for row in following["rows"]}=={"A","无地形","缺参数"}


def test_all_unavailable_cannot_be_published_as_zero():
    source=inputs()
    asset=source["networks"][0]["assets"][0]
    asset.pop("design_profile")
    with pytest.raises(ValueError,match="没有资料完整的计量对象") as caught:
        calculate_checked_workbench(terrain(),source,allow_partial_scope=True)
    assert caught.value.diagnostics[0]["code"]=="missing_profile"


def test_missing_alignment_with_disabled_sibling_does_not_abort_other_routes():
    source=inputs()
    active=add_route(source,"缺平面")
    route=source["networks"][-1]
    route.pop("alignment")
    route["assets"].append({**deepcopy(active),"asset_id":"明确不计","enabled":False})
    _,result=calculate_checked_workbench(terrain(),source,allow_partial_scope=True)
    assert [row["asset_id"] for row in result["rows"]]==["A"]
    assert {row["asset_id"] for row in result["excluded_assets"]}=={"缺平面","明确不计"}
    assert [row["code"] for row in result["calculation_deferred_assets"]]==["missing_alignment"]


@pytest.mark.parametrize(("problem", "expected_code"), [
    ("route_extent", "missing_alignment"),
    ("pipe_profile_extent", "missing_profile"),
    ("culvert_profile_extent", "missing_profile"),
    ("actual_pipe_dimensions", "missing_pipe_dimensions"),
    ("pipe_material", "missing_construction"),
    ("layered_slopes", "missing_construction"),
])
def test_local_asset_input_issue_preserves_adjoining_calculation(problem, expected_code):
    source = inputs()
    _, baseline = calculate_checked_workbench(terrain(), source, allow_partial_scope=True)
    is_pipe = problem in {"pipe_profile_extent", "actual_pipe_dimensions", "pipe_material"}
    affected = add_route(source, "待核施工对象", pipe=is_pipe)
    if problem == "route_extent":
        affected["station_end"] = 112.
    elif problem in {"pipe_profile_extent", "culvert_profile_extent"}:
        if not is_pipe:
            affected.update(kind="culvert", section_type="rectangular_culvert")
        reference = "pipe_axis" if is_pipe else "inner_invert"
        affected["design_profile"] = normalize_design_profile([(100., 8.), (108., 8.)], reference=reference)
    elif problem == "actual_pipe_dimensions":
        affected["section"] = {}
    elif problem == "pipe_material":
        affected["section"].pop("material")
        affected["construction"]["pipe_seat"] = {"enabled": False}
    else:
        affected["construction"]["excavation_layer_mode"] = "surface_thickness"

    _, result = calculate_checked_workbench(terrain(), source, allow_partial_scope=True)
    row, = result["calculation_deferred_assets"]
    assert (row["asset_id"], row["route_id"], row["code"]) == ("待核施工对象", "待核施工对象", expected_code)
    assert row["station_start"] == 100. and row["station_end"] == affected["station_end"]
    assert row["reason"] and row in result["excluded_assets"] and "calculation_deferred" not in affected
    assert result["calculation_scope"] == "partial_assets" and not result["quantity_scope_complete"]
    assert {segment["asset_id"] for segment in result["segments"]} == {"A"}
    assert result["excavation_volume"] == baseline["excavation_volume"]
    assert result["backfill_volume"] == baseline["backfill_volume"]
    assert result_contract_is_current(result)


def test_normal_panel_continues_after_missing_cover_terrain_and_reopens_partial(ui,terrain_file,tmp_path):
    from openpyxl import load_workbook
    from 土石方计算.io.section_exporter import export_section_result

    app,create,_,warnings=ui
    panel=create()
    panel.auto_delivery.setChecked(False)
    source=inputs()
    pipe=add_route(source,"待覆土管道",x=250.,pipe=True)
    pipe["construction"]["burial_mode"]="cover_depth"
    pipe.pop("design_profile")
    dimensions=add_route(source,"待补管径",pipe=True)
    dimensions["construction"]["burial_mode"]="cover_depth"
    dimensions["section"]={}
    dimensions.pop("design_profile")
    panel._inputs=source
    panel.load_terrain_path(terrain_file)
    wait_for(app,lambda:not panel.runner.isRunning())
    panel.start_calculation()
    wait_for(app,lambda:not panel.runner.isRunning())
    assert panel._valid,panel.messages.toPlainText()
    assert "部分计量" in panel.summary.text()
    pending={row["asset_id"]:row["code"] for row in panel._result["calculation_deferred_assets"]}
    assert pending=={"待覆土管道":"missing_terrain","待补管径":"missing_pipe_dimensions"}
    target=tmp_path/"部分计量.xlsx"
    export_section_result(panel._result,target)
    saved=load_workbook(target,read_only=True,data_only=True)
    try:
        assert saved.sheetnames==["结构形式汇总","分建筑物工程量","结构分类汇总","待计区段"]
        summary=list(saved["结构形式汇总"].values)[1:]
        excavation=sum(row[3] for row in summary if row[1]=="天然开挖")
        assert excavation==pytest.approx(panel._result["excavation_volume"])
        detail=list(saved["分建筑物工程量"].values)[1:]
        assert not any(row[0] in {"待覆土管道","待补管径"} for row in detail)
        _, *pending_rows, total = saved["待计区段"].values
        assert {row[1] for row in pending_rows} == {"待覆土管道", "待补管径"}
        assert total[0] == "合计" and total[4] == pytest.approx(sum(row[4] for row in pending_rows))
    finally:
        saved.close()
    reopened=create()
    reopened.from_project_dict(panel.to_project_dict())
    assert reopened._valid and "部分计量" in reopened.summary.text()
    assert not warnings
