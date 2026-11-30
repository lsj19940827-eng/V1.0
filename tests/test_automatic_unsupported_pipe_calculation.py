"""The normal production calculation omits unsupported intervals automatically."""
from copy import deepcopy
import math

import numpy as np
import pytest
from openpyxl import load_workbook

from 土石方计算.models.terrain import TINModel
from 土石方计算.services.design_profiles import normalize_design_profile
from 土石方计算.services.network_alignment import build_ip_alignment
from 土石方计算.services.pipe_axis_continuity import calculate_checked_workbench
from 土石方计算.services.workbench_calculator import calculate_workbench, query_workbench_section
from 土石方计算.services.workbench_calculator import _collection
from 土石方计算.services.workbench_identity import result_contract_is_current


def terrain(valley=True, height=11.):
    xs=[-30.,0.,6.,10.,14.,20.,30.]
    zs=[height]*len(xs)
    if valley:zs[3]=8.
    points=np.array([(x,y,z) for x,z in zip(xs,zs) for y in (-30.,30.)])
    triangles=np.array([face for i in range(len(xs)-1)
        for face in ((2*i,2*i+2,2*i+3),(2*i,2*i+3,2*i+1))])
    return TINModel(points,triangles)


def source():
    alignment=build_ip_alignment([{"x":0.,"y":0.},{"x":20.,"y":0.}])
    asset={"asset_id":"P","name":"试验管段","kind":"pipe","section_type":"circular_siphon",
        "station_start":0.,"station_end":20.,"enabled":True,
        "section":{"inner_diameter":1.,"outer_diameter":1.2,"wall_thickness":.1,"material":"steel"},
        "construction":{"installation_mode":"buried","burial_mode":"actual_axis","target_mode":"restore_terrain",
            "topsoil_stripping_thickness_m":0.,
            "pipe_seat":{"enabled":False},"bedding_thickness":0.,"bedding_extension":0.,
            "working_space_left":.2,"working_space_right":.2,"excavation_slope_left":1.,"excavation_slope_right":1.},
        "design_profile":normalize_design_profile([{"station":0.,"elevation":10.},
            {"station":20.,"elevation":10.}],reference="pipe_axis")}
    return {"networks":[{"network_id":"N","name":"试验线路","alignment":alignment,"assets":[asset]}],
        "excluded":[],"pits":[],"diagnostics":[]}


def automatic_rows(payload):
    return [r for r in payload["excluded_assets"] if r.get("code")=="automatic_unsupported_pipe_range"]


@pytest.mark.parametrize("diameter", [None, .8])
def test_all_suspended_with_bore_preserves_terrain_and_delivers_range_table(tmp_path, diameter):
    from 土石方计算.io.section_exporter import export_section_result

    inputs = source()
    bore = {"asset_id": "bore", "name": "穿路顶管", "kind": "pipe", "source_type": "顶管",
            "section_type": "circular_culvert", "station_start": 20., "station_end": 30.}
    if diameter is not None:
        bore["D"] = diameter
    inputs["networks"][0]["assets"].append(bore)
    _, result = calculate_checked_workbench(terrain(False, 7.), inputs)

    assert result_contract_is_current(result)
    assert result["validation"]["automatic_unsupported_only"]
    assert result["inputs"]["terrain_choice"]["actual_mesh_sha256"]
    assert result["automatic_unsupported_pipe_ranges"]["total_length_m"] == 20.
    assert not result["sections"]
    old_result = deepcopy(result)
    old_result["inputs"]["terrain_choice"] = {"kind": "not_required_for_trenchless_only"}
    assert not result_contract_is_current(old_result)
    assert result["trenchless_excavation_rows"][0]["status"] == ("pending" if diameter is None else "calculated")
    if diameter is not None:
        assert result["trenchless_excavation_volume"] == pytest.approx(math.pi * 1.2**2 / 4 * 10.)
    target = tmp_path / "成果.xlsx"
    export_section_result(result, target)
    book = load_workbook(target, read_only=True, data_only=True)
    try:
        assert book["悬空区段"]["E3"].value == 20.
    finally:
        book.close()


@pytest.mark.parametrize("entry",[calculate_workbench,calculate_checked_workbench])
def test_normal_entry_skips_only_real_floating_range_and_exports_one_table(entry,tmp_path):
    from 土石方计算.io.section_exporter import export_section_result
    inputs=source();before=_collection(inputs)
    _,payload=entry(terrain(),inputs,accuracy={"profile_step":2.})
    rows=automatic_rows(payload)
    assert len(rows)==1
    a,b=rows[0]["station_start"],rows[0]["station_end"]
    saved = payload["inputs"]["workbench"]
    for asset in saved["networks"][0]["assets"]:
        skipped = query_workbench_section(None, saved, asset["asset_id"], (a+b)/2)
        assert skipped["skip_code"] == "automatic_unsupported_pipe_range"
        assert skipped["excluded_range"]["asset_id"] == rows[0]["asset_id"]
    assert a==pytest.approx(6.+(11.-9.4)/.75,abs=1e-6)
    assert b==pytest.approx(10.+(9.4-8.)/.75,abs=1e-6)
    assert rows[0]["length_m"]==pytest.approx(b-a)
    assert _collection(inputs)==before
    assert payload["status"]=="READY" and result_contract_is_current(payload)
    assert payload["support_validation"]["passed"]
    assert all(min(s["station_end"],b)-max(s["station_start"],a)<=1e-8 for s in payload["segments"])
    assert math.fsum(s["length"] for s in payload["segments"])==pytest.approx(20.-(b-a))
    for key in ("excavation_volume","backfill_volume","embankment_volume"):
        assert payload[key]==pytest.approx(math.fsum(s[key] for s in payload["segments"]))
    target=tmp_path/"工程量.xlsx"
    export_section_result(payload,target)
    book=load_workbook(target,read_only=True,data_only=True)
    try:
        assert book.sheetnames==["结构形式汇总","分建筑物工程量","结构分类汇总","悬空区段"]
        actual=list(book["悬空区段"].values)
        assert actual[1][:2]==("试验线路","试验管段")
        assert actual[1][2:]==pytest.approx((a,b,b-a))
    finally:book.close()


def test_recalculation_is_stable_and_changed_terrain_recovers_previous_gap():
    _,first=calculate_checked_workbench(terrain(),source(),accuracy={"profile_step":2.})
    _,again=calculate_checked_workbench(terrain(),first["inputs"]["workbench"],accuracy={"profile_step":2.})
    assert first["input_hash"]==again["input_hash"]
    assert first["quantities"]==again["quantities"]
    _,recovered=calculate_checked_workbench(terrain(False),again["inputs"]["workbench"],accuracy={"profile_step":2.})
    assert not automatic_rows(recovered)
    assert [(a["station_start"],a["station_end"]) for a in recovered["assets"]]==[(0.,20.)]
    assert result_contract_is_current(recovered)


def test_all_floating_has_no_measured_rows_but_exportable_range_table(tmp_path):
    from 土石方计算.io.section_exporter import export_section_result
    from 土石方计算.services.network_section_calculator import section_result_publishable
    result,payload=calculate_checked_workbench(terrain(False,7.),source(),accuracy={"profile_step":2.})
    assert payload["validation"]["automatic_unsupported_only"]
    assert not payload["assets"] and not payload["sections"] and not payload["segments"]
    assert result.publishable and section_result_publishable(payload) and result_contract_is_current(payload)
    assert len(automatic_rows(payload))==1
    target=tmp_path/"全悬空工程量.xlsx"
    export_section_result(payload,target)
    book=load_workbook(target,read_only=True,data_only=True)
    try:
        assert list(book["分建筑物工程量"].values)==[("建筑物","结构形式","项目","单位","数量")]
        assert book["悬空区段"]["E2"].value==20.
    finally:book.close()
    _,recovered=calculate_checked_workbench(terrain(False),payload["inputs"]["workbench"],accuracy={"profile_step":2.})
    assert recovered["sections"] and not automatic_rows(recovered)


def test_point_query_returns_neutral_skipped_range_without_an_area_quantity():
    inputs=source()
    record=query_workbench_section(terrain(),inputs,"P",10.)
    assert record["skipped"] is True and record["roles"]=={}
    assert "悬空区段" in record["message"] and "已跳过" in record["message"]
    _,payload=calculate_checked_workbench(terrain(),inputs,accuracy={"profile_step":2.})
    saved=query_workbench_section(terrain(),payload["inputs"]["workbench"],"P",10.)
    assert saved["skipped"] and saved["excluded_range"]["length_m"]==pytest.approx(record["excluded_range"]["length_m"])


def test_saved_list_cannot_lose_an_interval_while_retaining_ready_status():
    _,payload=calculate_checked_workbench(terrain(),source(),accuracy={"profile_step":2.})
    tampered=deepcopy(payload)
    tampered["excluded_assets"]=[]
    assert not result_contract_is_current(tampered)


def test_legacy_unaffected_snapshot_keeps_its_original_contract_and_numbers():
    _,payload=calculate_workbench(terrain(False),source(),accuracy={"profile_step":2.})
    old=deepcopy(payload)
    old["calculation_contract"]=old["inputs"]["calculation_contract"]="workbench_engineering_sections_4.11_trenchless_bore"
    before=deepcopy(old)
    assert result_contract_is_current(old)
    assert old==before


def test_missing_pipe_terrain_is_listed_separately_in_partial_calculation():
    inputs=source()
    other=deepcopy(inputs["networks"][0])
    other.update(network_id="M",name="缺测线路",
        alignment=build_ip_alignment([{"x":100.,"y":0.},{"x":120.,"y":0.}]))
    other["assets"][0].update(asset_id="M",name="缺测管段")
    inputs["networks"].append(other)
    _,payload=calculate_checked_workbench(terrain(False),inputs,
        accuracy={"profile_step":2.},allow_partial_scope=True)
    assert not automatic_rows(payload)
    assert [r["asset_id"] for r in payload["rows"]]==["P"]
    assert not payload.get("calculation_deferred_assets")
    missing=payload["terrain_unmeasured_ranges"]
    assert missing["range_count"]==1 and missing["total_length_m"]==20.
    assert missing["ranges"][0]["source_asset_id"]=="M"
    assert result_contract_is_current(payload)
