"""Real atomic one-click exports for partially and wholly unsupported pipes."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path

import ezdxf
import pytest
from openpyxl import load_workbook
from shapely.geometry import Polygon

from test_automatic_unsupported_pipe_calculation import source, terrain
from 土石方计算.io.independent_terrain import load_terrain, save_terrain
from 土石方计算.services.pipe_axis_continuity import calculate_checked_workbench
from 土石方计算.services.unsupported_pipe_scope import (
    AUTOMATIC_UNSUPPORTED_PIPE_CODE, automatic_scope_matches_snapshot,
    has_automatic_source_assets,
)
from 土石方计算.services.workbench_calculator import _collection
from 土石方计算.services.workbench_delivery import (
    delivery_project_path, delivery_support_directory, read_delivery_manifest, save_workbench_delivery,
)
from 土石方计算.services.workbench_identity import result_contract_is_current
from app_渠系计算前端.project_codec import ProjectCodec


def saved_case(tmp_path, *, all_unsupported=False, fully_supported=False):
    raw=terrain(False,7.) if all_unsupported else terrain(False,11.) if fully_supported else terrain()
    path=tmp_path/"实际地形.npz"
    save_terrain(raw,path)
    tin=load_terrain(path)
    inputs=source();before=_collection(inputs)
    _,payload=calculate_checked_workbench(tin,inputs,accuracy={"profile_step":2.})
    assert _collection(inputs)==before
    assert result_contract_is_current(payload)
    return payload,path


def automatic_rows(payload):
    return [r for r in payload["excluded_assets"] if r.get("code")==AUTOMATIC_UNSUPPORTED_PIPE_CODE]


def check_manifest(directory):
    manifest=read_delivery_manifest(directory)
    for record in manifest["files"]:
        path=directory/record["path"]
        assert path.stat().st_size==record["size"]
        assert hashlib.sha256(path.read_bytes()).hexdigest()==record["sha256"]
    return manifest


def reopened_state(directory, payload):
    state=ProjectCodec.read(delivery_project_path(directory))["earthwork_panel"]
    assert state["result_status"]=="READY" and not state.get("resource_issues")
    saved=state["last_result"]
    assert saved["input_hash"]==payload["input_hash"]
    assert saved["calculation_contract"]==payload["calculation_contract"]
    assert saved["quantities"]==payload["quantities"]
    assert automatic_rows(saved)==automatic_rows(payload)
    assert automatic_scope_matches_snapshot(saved,saved["inputs"]["workbench"])
    assert result_contract_is_current(saved)
    assert has_automatic_source_assets(state["workbench_inputs"])
    portable=Path(state["terrain"]["path"])
    assert portable.is_file()
    return state


def test_partial_range_real_delivery_keeps_separate_openings_workbook_and_reopenable_project(tmp_path,monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"cache"))
    payload,terrain_path=saved_case(tmp_path)
    before=deepcopy(payload)
    directory=tmp_path/"部分悬空成果"
    save_workbench_delivery(payload,directory,drawing_options={"all_sections":True,"interval":2.,"scale":1000})
    assert payload==before
    row=automatic_rows(payload)[0];a,b=row["station_start"],row["station_end"]
    book=load_workbook(directory/"工程量.xlsx",read_only=True,data_only=True)
    try:
        assert book.sheetnames==["结构形式汇总","分建筑物工程量","结构分类汇总","悬空区段"]
        assert tuple(book["悬空区段"].values)[1][2:]==pytest.approx((a,b,b-a))
        details=list(book["分建筑物工程量"].values)[1:]
        assert sum(r[4] for r in details if r[2]=="天然开挖")==pytest.approx(payload["excavation_volume"])
        assert sum(r[4] for r in details if r[2]=="土石回填")==pytest.approx(payload["manual_backfill_volume"])
        assert sum(r[4] for r in details if r[2]=="土石填筑")==pytest.approx(payload["mechanical_backfill_volume"])
        assert sum(r[4] for r in details if r[2]=="周边回填合计")==pytest.approx(payload["backfill_volume"])
        assert all(r[2]!="非开挖洞挖" for r in details)
    finally:book.close()
    drawing=ezdxf.readfile(directory/"挖填平面外包络.dxf")
    assert not drawing.audit().errors
    boundaries=list(drawing.modelspace().query('LWPOLYLINE[layer=="开挖开口线"]'))
    assert len(boundaries)==2
    sides=[]
    for entity in boundaries:
        ring=Polygon(list(entity.get_points("xy")))
        assert entity.closed and ring.is_valid and ring.exterior.is_simple
        assert drawing.layers.get(entity.dxf.layer).is_off()
        if ring.bounds[2]<=a+1e-6:sides.append("before")
        elif ring.bounds[0]>=b-1e-6:sides.append("after")
        else:pytest.fail("开口线跨越了本次跳过的悬空区间")
    assert set(sides)=={"before","after"}
    section_audit=json.loads((delivery_support_directory(directory)/"施工断面.dxf.audit.json").read_text(encoding="utf8"))
    assert section_audit["display_section_count"]==len(payload["sections"])
    assert section_audit["saved_viewport_group_isolation_verified"]
    assert all(not (a+1e-8<s["station"]<b-1e-8) for s in section_audit["sections"])
    state=reopened_state(directory,payload)
    assert hashlib.sha256(Path(state["terrain"]["path"]).read_bytes()).hexdigest()==hashlib.sha256(terrain_path.read_bytes()).hexdigest()
    manifest=check_manifest(directory)
    assert manifest["section_count"]==len(payload["sections"])
    assert manifest["quantities"]["excavation_volume"]==payload["excavation_volume"]
    for key in ("manual_backfill_volume", "mechanical_backfill_volume"):
        assert state["last_result"][key] == manifest["quantities"][key] == payload[key]


def test_all_unsupported_real_delivery_has_range_table_and_project_without_drawing_dispatch(tmp_path,monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"cache"))
    payload,_=saved_case(tmp_path,all_unsupported=True)
    assert payload["validation"]["automatic_unsupported_only"]
    assert not payload["validation"].get("trenchless_only")
    assert not payload.get("trenchless_excavation_rows")
    assert payload.get("trenchless_excavation_volume",0.)==0.
    from 土石方计算.io import section_exporter
    original=section_exporter.export_section_result;calls=[]
    def checked_export(data,path,*args,**kwargs):
        assert Path(path).suffix.lower()!=".dxf", "无已计量断面时不应调用任何图纸导出"
        calls.append(Path(path).name)
        return original(data,path,*args,**kwargs)
    monkeypatch.setattr(section_exporter,"export_section_result",checked_export)
    directory=tmp_path/"全悬空成果"
    before=deepcopy(payload)
    save_workbench_delivery(payload,directory)
    assert payload==before and calls==["工程量.xlsx"]
    assert {path.name for path in directory.iterdir()}=={"工程量.xlsx"}
    book=load_workbook(directory/"工程量.xlsx",read_only=True,data_only=True)
    try:
        assert book.sheetnames==["结构形式汇总","分建筑物工程量","悬空区段"]
        assert book["分建筑物工程量"].max_row==1
        assert book["悬空区段"]["E2"].value==20.
    finally:book.close()
    state=reopened_state(directory,payload)
    assert not state["last_result"]["sections"]
    # The saved baseline remains editable/recalculable after the terrain changes.
    _,recovered=calculate_checked_workbench(terrain(False,11.),state["workbench_inputs"],accuracy={"profile_step":2.})
    assert recovered["sections"] and not automatic_rows(recovered)
    assert result_contract_is_current(recovered)
    manifest=check_manifest(directory)
    assert manifest["section_count"]==0 and manifest["segment_count"]==0
    assert "平均断面法" not in manifest["sampling_note"]
    assert all(value==0. for value in manifest["quantities"].values())


def test_one_click_rejects_lost_automatic_list_without_publishing_partial_files(tmp_path,monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"cache"))
    payload,_=saved_case(tmp_path)
    payload["excluded_assets"]=[]
    directory=tmp_path/"不完整的成果"
    with pytest.raises(ValueError):save_workbench_delivery(payload,directory)
    assert not directory.exists()
    assert not list(tmp_path.glob(".earthwork-delivery-*"))


@pytest.mark.parametrize("contract",[
    "workbench_engineering_sections_4.11_trenchless_bore",
    "workbench_engineering_sections_4.10_special_pipe_material_lengths",
])
def test_compatible_historical_one_click_retains_contract_hash_and_original_quantities(tmp_path,monkeypatch,contract):
    from 土石方计算.services.independent_project import input_hash,terrain_identity
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"cache"))
    historical,_=saved_case(tmp_path,fully_supported=True)
    assert not automatic_rows(historical)
    historical["calculation_contract"]=historical["inputs"]["calculation_contract"]=contract
    historical["input_hash"]=input_hash(historical["inputs"],terrain_identity(historical["terrain"]))
    assert result_contract_is_current(historical)
    before=deepcopy(historical)
    directory=tmp_path/"历史成果"
    save_workbench_delivery(historical,directory)
    assert historical==before
    saved=ProjectCodec.read(delivery_project_path(directory))["earthwork_panel"]
    assert saved["result_status"]=="READY" and not saved.get("resource_issues")
    result=saved["last_result"]
    assert result["calculation_contract"]==contract
    assert result["input_hash"]==historical["input_hash"]
    assert result["quantities"]==historical["quantities"]
    assert result_contract_is_current(result)
    book=load_workbook(directory/"工程量.xlsx",read_only=True,data_only=True)
    try:assert book.sheetnames==["结构形式汇总","分建筑物工程量","结构分类汇总"]
    finally:book.close()
