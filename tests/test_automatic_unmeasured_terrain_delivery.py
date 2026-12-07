"""Normal calculation, station lookup and delivery with local survey gaps."""
from copy import deepcopy
import math

import ezdxf
import numpy as np
import pytest
from openpyxl import load_workbook

from test_automatic_unsupported_pipe_calculation import source, terrain
from app_渠系计算前端.project_codec import ProjectCodec
from 土石方计算.io.independent_terrain import load_terrain, save_terrain
from 土石方计算.models.terrain import TINModel
from 土石方计算.services.pipe_axis_continuity import calculate_checked_workbench
from 土石方计算.services.unmeasured_terrain_scope import (
    AUTOMATIC_TERRAIN_GAP_CODE, AUTOMATIC_TERRAIN_GAP_FIELD,
)
from 土石方计算.services.workbench_calculator import _collection, query_workbench_section
from 土石方计算.services.workbench_delivery import delivery_project_path, save_workbench_delivery
from 土石方计算.services.workbench_identity import result_contract_is_current


def strips(*intervals):
    points = []
    faces = []
    for start, end, z in intervals:
        index = len(points)
        points.extend((x, y, z) for x in (start, end) for y in (-30., 30.))
        faces.extend(((index, index+2, index+3), (index, index+3, index+1)))
    return TINModel(np.asarray(points), np.asarray(faces))


def test_local_hole_between_sections_splits_volume_and_station_lookup():
    tin = strips((-10., 6.99, 11.), (7.01, 30., 11.))
    data = source()
    original = _collection(data)
    _, payload = calculate_checked_workbench(tin, data, accuracy={"profile_step": 5.})
    assert _collection(data) == original
    report = payload[AUTOMATIC_TERRAIN_GAP_FIELD]
    assert report["range_count"] == 1
    gap = report["ranges"][0]
    a, b = gap["station_start"], gap["station_end"]
    assert 6.94 <= a <= 6.99
    assert 7.01 <= b <= 7.06
    assert math.fsum(s["length"] for s in payload["segments"]) == pytest.approx(20. - (b-a))
    assert all(s["station_end"] <= a+1e-8 or s["station_start"] >= b-1e-8 for s in payload["segments"])
    assert result_contract_is_current(payload)
    altered = deepcopy(payload)
    altered["excluded_assets"] = []
    assert not result_contract_is_current(altered)
    for current in (data, payload["inputs"]["workbench"]):
        record = query_workbench_section(tin, current, "P", 7.)
        assert record["skipped"] and record["skip_code"] == AUTOMATIC_TERRAIN_GAP_CODE
        assert not record["roles"]
    _, same = calculate_checked_workbench(tin, payload["inputs"]["workbench"], accuracy={"profile_step": 5.})
    assert same["input_hash"] == payload["input_hash"]
    _, recovered = calculate_checked_workbench(terrain(False), same["inputs"]["workbench"], accuracy={"profile_step": 5.})
    assert AUTOMATIC_TERRAIN_GAP_FIELD not in recovered
    assert math.fsum(s["length"] for s in recovered["segments"]) == pytest.approx(20.)


def test_gap_and_suspension_are_distinct_on_one_route(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path/"cache"))
    terrain_path = tmp_path/"地形.npz"
    save_terrain(strips((-10., 5., 11.), (8., 30., 7.)), terrain_path)
    result, payload = calculate_checked_workbench(load_terrain(terrain_path), source())
    assert result.publishable and result_contract_is_current(payload)
    assert payload[AUTOMATIC_TERRAIN_GAP_FIELD]["range_count"] == 1
    assert payload["automatic_unsupported_pipe_ranges"]["range_count"] == 1
    assert payload["sections"] and all(s["station"] <= 5.+1e-7 for s in payload["sections"])
    delivery = tmp_path/"成果"
    save_workbench_delivery(payload, delivery)
    book = load_workbook(delivery/"工程量.xlsx", data_only=True, read_only=True)
    try:
        for name, field in [
            ("地形缺测区段", AUTOMATIC_TERRAIN_GAP_FIELD),
            ("悬空区段", "automatic_unsupported_pipe_ranges"),
        ]:
            rows = list(book[name].values)
            assert rows[0][2:5] == ("起桩（m）", "终桩（m）", "长度（m）")
            assert all(book[name].cell(2, col).number_format.endswith(".000") for col in (3, 4, 5))
            assert rows[1][:2] == ("试验线路", "试验管段")
            assert rows[-1][4] == pytest.approx(payload[field]["total_length_m"])
    finally:
        book.close()
    drawing = ezdxf.readfile(delivery/"挖填平面外包络.dxf")
    outlines = list(drawing.modelspace().query('LWPOLYLINE[layer=="开挖开口线"]'))
    assert len(outlines) == 1 and outlines[0].closed
    assert max(x for x, _ in outlines[0].get_points("xy")) <= 5.+1e-7
    state = ProjectCodec.read(delivery_project_path(delivery))["earthwork_panel"]
    assert state["result_status"] == "READY"
    saved = state["last_result"]
    assert saved["input_hash"] == payload["input_hash"]
    assert saved[AUTOMATIC_TERRAIN_GAP_FIELD] == payload[AUTOMATIC_TERRAIN_GAP_FIELD]


def test_all_unmeasured_returns_ready_scope_table_without_drawings(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path/"cache"))
    terrain_path = tmp_path/"地形.npz"
    save_terrain(strips((30., 40., 11.)), terrain_path)
    tin = load_terrain(terrain_path)
    result, payload = calculate_checked_workbench(tin, source())
    assert result.publishable and result_contract_is_current(payload)
    assert payload["validation"]["automatic_terrain_unmeasured_only"]
    assert not payload["sections"] and not payload["segments"]
    assert payload[AUTOMATIC_TERRAIN_GAP_FIELD]["total_length_m"] == 20.
    delivery = tmp_path/"范围成果"
    save_workbench_delivery(payload, delivery)
    assert {path.name for path in delivery.iterdir()} == {"工程量.xlsx"}
    book = load_workbook(delivery/"工程量.xlsx", data_only=True, read_only=True)
    try:
        assert book["地形缺测区段"]["E2"].value == 20.
        assert "悬空区段" not in book.sheetnames
    finally:
        book.close()
    state = ProjectCodec.read(delivery_project_path(delivery))["earthwork_panel"]
    assert state["result_status"] == "READY"
    skipped = query_workbench_section(tin, state["workbench_inputs"], "P", 10.)
    assert skipped["skip_code"] == AUTOMATIC_TERRAIN_GAP_CODE
    _, filled = calculate_checked_workbench(terrain(False), state["workbench_inputs"])
    assert filled["sections"]
