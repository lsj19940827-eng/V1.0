"""Bore quantities follow the normal workbench calculation and delivery path."""

from copy import deepcopy
from math import pi

from openpyxl import load_workbook
import pytest

from test_section_workbench_trenchless_scope import FIXED, mixed_inputs, terrain
from 土石方计算.adapters.workbench_sources import import_workbench_project
from 土石方计算.services.pipe_axis_continuity import calculate_checked_workbench
from 土石方计算.services.workbench_calculator import calculate_workbench
from 土石方计算.services.workbench_delivery import delivery_project_path, read_delivery_manifest, save_workbench_delivery
from 土石方计算.services.workbench_identity import result_contract_is_current


def test_mixed_workbench_keeps_open_cut_and_counts_both_bores():
    network, _ = mixed_inputs()
    reference_network = deepcopy(network)
    network["assets"][1]["D"] = 0.7
    network["assets"][3]["section"] = {"nominal_diameter_m": 0.9, "outer_diameter": 1.0}
    before = deepcopy(network["assets"])

    _, result = calculate_workbench(terrain(), network, accuracy=FIXED)
    _, reference = calculate_workbench(terrain(), reference_network, accuracy=FIXED)

    bores = sorted(result["trenchless_excavation_rows"], key=lambda row: row["station_start"])
    assert network["assets"] == before
    assert [row["construction_method"] for row in bores] == ["定向钻", "顶管"]
    assert [row["bore_diameter_m"] for row in bores] == pytest.approx([1.1, 1.3])
    assert [row["length_m"] for row in bores] == pytest.approx([10., 10.])
    expected = pi * (1.1**2 + 1.3**2) / 4 * 10.
    assert result["trenchless_excavation_volume"] == pytest.approx(expected)
    assert result["total_excavation_volume"] == pytest.approx(reference["excavation_volume"] + expected)
    assert result["sections"] == reference["sections"]
    assert result["segments"] == reference["segments"]
    assert result["backfill_volume"] == reference["backfill_volume"]

    historical = deepcopy(result)
    legacy_contract = "workbench_engineering_sections_4.10_special_pipe_material_lengths"
    historical["calculation_contract"] = historical["inputs"]["calculation_contract"] = legacy_contract
    for key in ("trenchless_excavation_rows", "trenchless_excavation_volume",
                "trenchless_excavation_complete", "total_excavation_volume"):
        historical.pop(key)
    snapshot = deepcopy(historical)
    assert not result_contract_is_current(historical)
    assert historical == snapshot


def test_imported_bore_only_project_delivers_without_terrain(tmp_path, monkeypatch):
    from app_渠系计算前端.project_codec import ProjectCodec

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "cache"))
    source = {"version": "2.0", "pressure_pipe_manager_data": {"pipes": {
        "drill": {"name": "穿路一", "structure_type": "定向钻", "start_mc": 0., "end_mc": 20., "D": 0.7,
                  "route_display_name": "东支管"},
        "jack": {"name": "穿路二", "structure_type": "顶管", "start_mc": 20., "end_mc": 50.,
                 "D": 0.7, "outer_diameter": 0.8},
    }}}
    inputs = import_workbench_project(source)
    _, result = calculate_checked_workbench(None, inputs, accuracy=FIXED)

    assert result["status"] == "READY"
    assert result["trenchless_excavation_complete"] is True
    assert not result["sections"] and not result["segments"]
    assert result["excavation_volume"] == result["backfill_volume"] == 0.
    expected = pi * (20. + 30.) * 1.1**2 / 4
    assert result["trenchless_excavation_volume"] == pytest.approx(expected)
    assert result["total_excavation_volume"] == pytest.approx(expected)

    delivery = tmp_path / "成果"
    save_workbench_delivery(result, delivery, project_snapshot=source)
    workbook = load_workbook(delivery / "工程量.xlsx", data_only=True, read_only=True)
    try:
        assert workbook.sheetnames == ["结构形式汇总", "分建筑物工程量", "非开挖洞挖明细"]
        detail = list(workbook["分建筑物工程量"].values)
        assert detail[0] == ("建筑物", "结构形式", "项目", "单位", "数量")
        quantities = {name: quantity for name, _category, project, unit, quantity in detail[1:]
                      if project == "非开挖洞挖" and unit == "m³"}
        assert quantities == pytest.approx({"穿路一": pi * 20. * 1.1**2 / 4,
                                             "穿路二": pi * 30. * 1.1**2 / 4})
        headers, *rows = workbook["非开挖洞挖明细"].values
        assert "计量说明" not in headers
        bores = {row[1]: dict(zip(headers, row)) for row in rows}
        assert bores["穿路一"]["施工方式"] == "定向钻" and bores["穿路二"]["施工方式"] == "顶管"
        assert [row["公称直径（mm）"] for row in bores.values()] == [700, 700]
        assert {name: row["线路"] for name, row in bores.items()} == {"穿路一": "东支管", "穿路二": "有压管道线路"}
        assert {name: row["洞挖量（m³）"] for name, row in bores.items()} == pytest.approx(quantities)
    finally:
        workbook.close()
    manifest = read_delivery_manifest(delivery)
    assert manifest["quantities"]["trenchless_excavation_volume"] == pytest.approx(expected)
    assert len(manifest["trenchless_excavation_rows"]) == 2
    assert {path.name for path in delivery.iterdir()} == {"工程量.xlsx"}
    saved = ProjectCodec.read(delivery_project_path(delivery))["earthwork_panel"]
    assert saved["result_status"] == "READY"
    assert saved["last_result"]["trenchless_excavation_rows"] == result["trenchless_excavation_rows"]
