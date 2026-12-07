import json
from copy import deepcopy

import pytest
from openpyxl import load_workbook

from app_渠系计算前端.project_codec import ProjectCodec
from tests.test_aqueduct_frame_generation import asset, layout
from tests.test_aqueduct_foundation_pit_quantities import flat_ground
from 土石方计算.io.workbench_drawings import save_xlsx
from 土石方计算.services.aqueduct_body_takeoff import BODY_PARTS, preview_body_range
from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames
from 土石方计算.services.network_alignment import NetworkAlignment
from 土石方计算.services.workbench_calculator import calculate_workbench, query_workbench_section
from 土石方计算.services.workbench_identity import result_contract_is_current


def adopted():
    source = asset()
    source.update(section_type="aqueduct_u", station_end=130.)
    source["section"] = {"material_grade": "C40", "aqueduct_body": {
        "template_id": "SZ1", "station_start": 100., "station_end": 130.,
        "spans": [15., 15.], "overrides": {"Wall": .22}, "hydraulics": {"Q": 7., "n": .014, "slope_inv": 1800.}}}
    return source


def measured_route(start, end):
    return NetworkAlignment([{"kind":"line", "station_start":start, "station_end":end, "length":end-start,
        "start_xy":[start-100., 0.], "end_xy":[end-100., 0.], "tangent_angle":0.}], [], start_station=start)


def test_parameterized_body_preserves_footings_and_workbook_project_roundtrip(tmp_path):
    source = adopted()
    ground, route = flat_ground(), measured_route(100., 130.)
    config = layout()
    config.pop("foundation_top_offset_m")
    config.update(stations=[115.], invert_to_column_top_m=1.2, foundation_mode="weathering",
                  weathering_foundation={"bearing_layer": "weak", "strong_top_depth_m": .8,
                      "strong_bottom_depth_m": 3., "weak_bottom_depth_m": 8., "embedment_m": .5,
                      "foundation_thickness_m": 1.},
                  foundation={"enabled": True, "length_m": 2., "width_m": 2., "material": "concrete", "grade": "C25",
                      "pit_construction": {**{f"working_space_{s}": 0. for s in ("left", "right", "front", "back")},
                          **{f"excavation_slope_{s}": 0. for s in ("left", "right", "front", "back")},
                          "bedding_thickness": 0., "bedding_extension": 0.}})
    config["columns"] = config["columns"][:1]
    source = generate_aqueduct_frames(source, ground, layout=config, alignment=route)
    source["section"]["quantity_rules"] = [{"id":"bearing_pad", "name":"橡胶支座", "unit":"count",
                                            "quantity":4, "material":"rubber", "scope_category":"support"}]
    inputs = {"networks": [{"network_id": "南渠", "alignment": route.to_dict(), "assets": [source]}]}
    original = deepcopy(inputs)
    expected = preview_body_range(source)
    result, payload = calculate_workbench(ground, inputs, accuracy={"profile_step": 20., "arc_segments": 32})
    assert original == inputs
    parent = next(row for row in payload["rows"] if row["asset_id"] == source["asset_id"])
    pit = next(row for row in payload["rows"] if row.get("generated_aqueduct_foundation"))
    assert parent["concrete_volume"] == pytest.approx(expected["total_m3"])
    assert pit["concrete_volume"] == pytest.approx(4.)
    measured = {i["component_id"]: i for i in payload["quantity_items"] if i["asset_id"] == source["asset_id"]}
    assert "concrete" not in measured
    assert measured["bearing_pad"]["quantity"] == 4
    column_volume = next(i["quantity"] for k,i in measured.items() if k.startswith("aqueduct_frame_"))
    for key in BODY_PARTS:
        item = measured["aqueduct_"+key]
        assert item["quantity"] == pytest.approx(expected[key+"_m3"])
        assert item["grade"] == "C40"
    assert payload["all_concrete_volume"] == pytest.approx(expected["total_m3"]+4+column_volume)
    assert result.quantities["concrete_volume"] == pytest.approx(expected["total_m3"]+4)
    assert result.quantities["all_concrete_volume"] == pytest.approx(payload["all_concrete_volume"])
    assert [r["span_start"] for r in payload["aqueduct_body_spans"]] == [100., 115.]
    joint = query_workbench_section(ground, inputs, source["asset_id"], 115.)
    assert joint["material_areas"]["concrete"] == 0.
    measured_cut = next(s for s in payload["sections"] if s["asset_id"] == source["asset_id"] and
                        any(c["component_id"] == "aqueduct_haunches" and c["section_measure"] > 0.
                            for c in s["quantity_components"]))
    single = query_workbench_section(ground, inputs, source["asset_id"], measured_cut["station"], measured_cut["side"])
    assert single["roles"]["concrete"]["weighted_area"] == pytest.approx(measured_cut["material_areas"]["concrete"])
    assert result_contract_is_current(payload)
    assert not result_contract_is_current({**payload, "aqueduct_body_policy": None})

    book = tmp_path/"工程量.xlsx"
    assert save_xlsx(payload, book)["saved_reopened"]
    sheet = load_workbook(book, read_only=True, data_only=True)
    try:
        rows = list(sheet["渡槽槽身逐跨"].values)
        assert len(rows) == 3
        assert sum(r[-1] for r in rows[1:]) == pytest.approx(expected["total_m3"])
        data = dict(zip(rows[0], rows[1]))
        assert [data[key] for key in ("内半径 R（m）", "直段高（m）", "槽壁厚（m）")] == pytest.approx(
            [payload["aqueduct_body_spans"][0]["inner_radius_m"], payload["aqueduct_body_spans"][0]["straight_height_m"], .22])
        assert [data[key] for key in ("设计流量Q（m³/s）","糙率n","水力坡降 1/N")] == [7., .014, 1800.]
        assert "排架扩大基础" in sheet.sheetnames
    finally:
        sheet.close()
    project = tmp_path/"渡槽.qxproj"
    project.write_text(json.dumps({"version": "2.0", "earthwork_panel": {"schema_version":"1.0", "kind":"section_workbench",
        "project_id":"aqueduct-test", "workbench_inputs":inputs, "last_result":payload}}, allow_nan=False), encoding="utf8")
    loaded = ProjectCodec.read(str(project))["earthwork_panel"]
    assert loaded["workbench_inputs"] == inputs
    assert loaded["last_result"]["aqueduct_body_spans"] == payload["aqueduct_body_spans"]


def test_sliced_asset_uses_original_cross_sections_and_cannot_duplicate_ties():
    source = adopted()
    full = preview_body_range(source)
    first = preview_body_range({**source, "station_end": 103.25})
    rest = {**source, "station_start": 103.25}
    preview = preview_body_range(rest)
    route = measured_route(rest["station_start"], rest["station_end"])
    _, payload = calculate_workbench(flat_ground(), {"networks":[{"network_id":"渠","alignment":route,
        "assets":[rest]}]}, accuracy={"profile_step":20.})
    for key in BODY_PARTS:
        k = key+"_m3"
        assert preview[k]+first[k] == pytest.approx(full[k])
        assert sum(row[k] for row in payload["aqueduct_body_spans"]) == pytest.approx(preview[k])
    assert payload["aqueduct_body_spans"][0]["station_start"] == 103.25
    assert payload["aqueduct_body_spans"][0]["span_start"] == 100.
    rest["section"]["quantity_rules"] = [{"id":"manual_ties","scope_category":"tie_rod","unit":"m3","material":"concrete"}]
    with pytest.raises(ValueError, match="重复.*拉杆"):
        calculate_workbench(flat_ground(), {"networks":[{"network_id":"渠","alignment":route,"assets":[rest]}]})
    rest["section"]["aqueduct_body"]["overrides"] = {"TieMode": 4, "TieN": 0}
    rest["section"]["quantity_rules"][0].update(quantity=.5, name="人工布置拉杆")
    _, manual = calculate_workbench(flat_ground(), {"networks":[{"network_id":"渠","alignment":route,"assets":[rest]}]})
    items = {item["component_id"]: item["quantity"] for item in manual["quantity_items"]}
    assert items["manual_ties"] == .5
    assert items["aqueduct_ties"] == 0.


def test_drawn_section_with_hydraulic_warning_exports_the_editor_span_quantities(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QDialog
    from app_渠系计算前端.earthwork.aqueduct_body_dialog import AqueductBodyDialog

    app = QApplication.instance() or QApplication([])
    source = asset()
    source.update(section_type="aqueduct_u", station_end=123., aqueduct_source_inputs={
        "Q": 100., "n": .014, "slope_inv": 1000.,
    })
    source["section"] = {"inner_radius": 1.2, "inner_height": 1.9}
    editor = AqueductBodyDialog(source)
    editor.spans_edit.setText("15 + 8")
    editor.apply_button.click()
    assert editor.result() == QDialog.Accepted
    assert editor.asset["section"]["aqueduct_body"]["hydraulic_refresh_error"]
    expected = editor._result["spans"]
    assert [r["tie_count"] for r in expected] == [11, 6]
    route = measured_route(100., 123.)
    inputs = {"networks": [{"network_id": "南渠", "alignment": route.to_dict(), "assets": [editor.asset]}]}
    _, payload = calculate_workbench(flat_ground(), inputs, accuracy={"profile_step": 20.})
    book = tmp_path / "逐跨施工图算量.xlsx"
    assert save_xlsx(payload, book)["saved_reopened"]
    workbook = load_workbook(book, read_only=True, data_only=True)
    try:
        headers, *values = workbook["渡槽槽身逐跨"].values
        exported = [dict(zip(headers, row)) for row in values]
        assert [row["全跨拉杆数"] for row in exported] == [11, 6]
        for column, key in (("槽身标准段m³", "shell_m3"), ("端肋增量m³", "ribs_m3"),
                            ("加腋增量m³", "haunches_m3"), ("拉杆增量m³", "ties_m3"),
                            ("槽身混凝土合计m³", "total_m3")):
            assert [row[column] for row in exported] == pytest.approx([r[key] for r in expected])
    finally:
        workbook.close()
