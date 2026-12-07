"""The one-click directory contains only the verified public deliverables."""
from copy import deepcopy
import hashlib
import json

import ezdxf
from openpyxl import load_workbook
import pytest

from test_section_workbench_ui import terrain_file, inputs


def test_delivery_includes_saved_classification_and_binds_its_actual_bytes(terrain_file, tmp_path, monkeypatch):
    from 土石方计算.io.independent_terrain import load_terrain
    from 土石方计算.services.workbench_calculator import calculate_workbench
    from 土石方计算.services.workbench_delivery import (
        delivery_support_directory, read_delivery_manifest, save_workbench_delivery,
    )

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "application-cache"))
    _, payload = calculate_workbench(load_terrain(terrain_file), inputs(), accuracy={"profile_step": 5.})
    before = deepcopy(payload)
    directory = tmp_path / "分类成果"
    save_workbench_delivery(payload, directory)
    expected_files = {"工程量.xlsx", "施工断面.dxf", "挖填平面外包络.dxf"}
    assert {path.name for path in directory.iterdir()} == expected_files
    book_path = directory / "工程量.xlsx"
    book = load_workbook(book_path, read_only=True, data_only=True)
    try:
        summary = list(book["结构分类汇总"].values)
        assert summary[0][:3] == ("结构分类", "区段数", "计量长度（m）")
        assert summary[1][0] == "明渠-矩形"
        assert summary[1][3] == pytest.approx(payload["excavation_volume"])
    finally:
        book.close()
    support = delivery_support_directory(directory)
    manifest = read_delivery_manifest(directory)
    assert {record["path"] for record in manifest["files"]} == expected_files
    for record in manifest["files"]:
        path = directory / record["path"]
        audit = json.loads((support / (path.name + ".audit.json")).read_text(encoding="utf8"))
        assert audit["path"] == str(path)
        assert audit["sha256"] == record["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    section_audit = json.loads((support / "施工断面.dxf.audit.json").read_text(encoding="utf8"))
    assert not section_audit["plan_included"] and not section_audit["profile_included"]
    drawing = ezdxf.readfile(directory / "挖填平面外包络.dxf")
    openings = list(drawing.modelspace().query('LWPOLYLINE[layer=="开挖开口线"]'))
    assert openings and all(entity.closed for entity in openings)
    assert drawing.layers.get("开挖开口线").is_off()
    assert drawing.layers.get("填筑边界线").is_off()
    assert drawing.layers.get("挖填联合包络线").is_on()
    assert payload == before
