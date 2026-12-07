"""Production exports share compact quantities without changing measured values."""
from copy import deepcopy
import json

import ezdxf
from openpyxl import load_workbook
import pytest

from test_section_workbench_trenchless_scope import FIXED, network, pipe, terrain
from 土石方计算.io.concise_quantities import quantity_records, save_concise_xlsx, section_quantity_labels
from 土石方计算.io.section_exporter import export_section_result
from 土石方计算.services.workbench_calculator import calculate_workbench


@pytest.fixture
def measured():
    asset = pipe("测试管段", 0., 10.)
    asset["construction"]["topsoil_stripping_thickness_m"] = 0.
    asset["construction"]["bedding_material"] = "sand"
    asset["construction"]["backfill_partition"] = {"above_crown_height_m": 0.5}
    _, result = calculate_workbench(terrain(), {"networks": [network([asset], 10.)]}, accuracy=FIXED)
    return result


def test_production_xlsx_contains_classified_projects_and_earthwork_totals(tmp_path, measured):
    before = deepcopy(measured)
    path = tmp_path / "工程量.xlsx"
    export_section_result(measured, path)
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        assert wb.sheetnames == ["结构形式汇总", "分建筑物工程量", "结构分类汇总"]
        summary = list(wb["结构形式汇总"].values)
        assert summary[0] == ("结构形式", "项目", "单位", "数量")
        values = {(category, name, unit): amount for category, name, unit, amount in summary[1:]}
        assert values[("有压管道", "天然开挖", "m³")] == pytest.approx(measured["excavation_volume"])
        assert values[("有压管道", "砂垫层", "m³")] == pytest.approx(measured["bedding_volume"])
        assert values[("有压管道", "土石回填", "m³")] == pytest.approx(measured["manual_backfill_volume"])
        assert values[("有压管道", "土石填筑", "m³")] == pytest.approx(measured["mechanical_backfill_volume"])
        details = {name: amount for _, _, name, _, amount in list(wb["分建筑物工程量"].values)[1:]}
        assert details["土石回填"] + details["土石填筑"] == pytest.approx(details["周边回填合计"])
        assert details["新增填筑"] == pytest.approx(measured["embankment_volume"])
        walls = [item for item in measured["quantity_items"] if item["component_id"].startswith("pipe_wall_")]
        for item in walls:
            assert any(row[3] == pytest.approx(item["quantity"]) for row in summary[1:] if row[1] == item["name"])
        headers, pipe, total = wb["结构分类汇总"].values
        assert dict(zip(headers, pipe)) == {
            "结构分类": "有压管道", "区段数": 1, "计量长度（m）": 10.,
            "天然开挖（m³）": pytest.approx(measured["excavation_volume"]),
            "周边回填合计（m³）": pytest.approx(measured["backfill_volume"]),
            "土石回填（m³）": pytest.approx(measured["manual_backfill_volume"]),
            "土石填筑（m³）": pytest.approx(measured["mechanical_backfill_volume"]),
            "新增填筑（m³）": pytest.approx(measured["embankment_volume"]),
            "总填方（m³）": pytest.approx(measured["total_fill_volume"]),
        }
        assert total[0] == "全线合计" and total[1:] == pipe[1:]
        text = "\n".join(str(value) for sheet in wb for row in sheet.values for value in row if value is not None)
        assert all(word not in text for word in ("仅供", "免责声明", "假定", "复核", "SHA256", "计量依据"))
    finally:
        wb.close()
    assert measured == before
    assert json.loads(path.with_suffix(".xlsx.audit.json").read_text(encoding="utf8"))["concise"]


def test_partial_backfill_split_preserves_missing_values_and_measured_zero(tmp_path):
    pressure_pipe = {"asset_id": "p", "name": "埋管段", "kind": "pipe", "backfill_volume": 12.,
                     "manual_backfill_volume": 12., "mechanical_backfill_volume": 0., "embankment_volume": 2.}
    tunnel = {"asset_id": "t", "name": "隧洞段", "kind": "tunnel", "backfill_volume": 6.,
              "manual_backfill_volume": None, "embankment_volume": 1.}
    path = tmp_path / "工程量.xlsx"
    save_concise_xlsx({"rows": [pressure_pipe, tunnel]}, path)
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        details = list(wb["分建筑物工程量"].values)[1:]
        assert ("埋管段", "有压管道", "土石填筑", "m³", 0.) in details
        assert all(row[2] not in {"土石回填", "土石填筑"} for row in details if row[0] == "隧洞段")
        headers, *rows = wb["结构分类汇总"].values
        values = {row[0]: dict(zip(headers, row)) for row in rows}
        assert values["隧洞"]["土石回填（m³）"] is None
        assert values["隧洞"]["土石填筑（m³）"] is None
        assert values["全线合计"]["周边回填合计（m³）"] == 18.
        assert values["全线合计"]["新增填筑（m³）"] == 3.
    finally:
        wb.close()


def test_connection_workbook_labels_estimated_culvert_and_its_source(tmp_path):
    asset = {"asset_id": "estimate-1", "name": "闸前连接段（估算）", "section_type": "circular_culvert",
             "construction": {"target_mode": "restore_terrain"}}
    candidate = {"name": "闸前连接段", "source_kind": "missing_ip_gap", "status": "estimated",
                 "station_start": 100., "station_end": 105., "length_m": 5.,
                 "estimated_asset_ids": [asset["asset_id"]], "profile": {"basis": "按现有内底高程"},
                 "reasons": []}
    estimate = {"asset_id": asset["asset_id"], "section_type": "circular_culvert",
                "basis": "沿用相邻圆管涵的施工包络", "envelope_diameter_m": 1.4,
                "diameter_basis": "nominal_dn_construction_envelope",
                "reference_station_start": 80., "reference_station_end": 100.}
    payload = {"inputs": {"workbench": {"networks": [{"assets": [asset]}],
                                        "transition_candidates": [candidate], "connector_estimates": [estimate]}},
               "rows": [{**asset, "excavation_volume": 50., "backfill_volume": 40., "embankment_volume": 0.}]}
    path = tmp_path / "连接段工程量.xlsx"
    save_concise_xlsx(payload, path)
    book = load_workbook(path, read_only=True)
    try:
        headers, row = book["连接段"].values
        saved = dict(zip(headers, row))
        assert saved["采用断面"] == "圆管涵"
        assert saved["计量状态"] == "估算已计"
        assert saved["天然开挖（m³）"] == 50.
        assert saved["周边回填（m³）"] == 40. and "土石回填（m³）" not in saved
        assert "施工包络直径 1.4 m（公称直径 DN）" in saved["处理说明"]
        assert "参考断面 K0+080.000～K0+100.000" in saved["处理说明"]
        assert "按现有内底高程" in saved["处理说明"]
    finally:
        book.close()


def test_production_section_dxf_has_only_short_quantity_labels(tmp_path, measured):
    before = deepcopy(measured)
    path = tmp_path / "断面算量.dxf"
    export_section_result(measured, path, drawing_options={"scale": 0})
    doc = ezdxf.readfile(path)
    texts = [e.plain_text() for layout in doc.layouts for e in layout.query("MTEXT")]
    assert any("砂垫层" in text and "m2" in text for text in texts)
    assert any("天然开挖" in text and "m2" in text for text in texts)
    assert not any(word in text for text in texts for word in ("壁厚", "轴▽", "施工外径", "仅外包络", "暂按", "挖坡"))
    assert all(layout.name == "Model" or layout.name.startswith("横断面") for layout in doc.layouts)
    assert not list(doc.modelspace().query("DIMENSION TEXT"))
    assert not doc.audit().errors
    assert measured == before


def test_placeholder_pressure_pipe_title_uses_engineering_form_not_shared_culvert_geometry(tmp_path):
    asset=pipe('-',0.,10.)
    _,source=calculate_workbench(terrain(),{'networks':[network([asset],10.)]},accuracy=FIXED)
    path=tmp_path/'有压管道断面.dxf'
    export_section_result(source,path)
    doc=ezdxf.readfile(path)
    titles=[entity.plain_text() for layout in doc.layouts for entity in layout.query('MTEXT')
            if 'K0+' in entity.plain_text()]
    assert titles and all(title.startswith('有压管道') for title in titles)
    assert all('圆管涵' not in title for title in titles)


def test_standalone_opening_dxf_only_has_visible_excavation_at_world_coordinates(tmp_path, measured):
    path = tmp_path / "开挖线.dxf"
    export_section_result(measured, path, drawing_options={"opening_only": True})
    doc = ezdxf.readfile(path)
    entities = list(doc.modelspace())
    assert entities and all(e.dxf.layer == "开挖开口线" and e.closed for e in entities)
    assert not doc.layers.get("开挖开口线").is_off()
    audit = json.loads(path.with_suffix(".dxf.audit.json").read_text(encoding="utf8"))
    assert audit["world_coordinates_unchanged"]
    assert audit["plan"]["opening_boundaries"]["saved_world_xy_verified"]
    assert {r["role"] for r in audit["plan"]["opening_boundaries"]["contours"]} == {"excavation"}


def test_material_components_are_not_added_to_the_same_material_subtotal_twice(measured):
    records = quantity_records(measured)
    assert sum(row[-1] for row in records if row[2] == "砂垫层") == pytest.approx(measured["bedding_volume"])
    assert not any(row[2] == "垫层" for row in records)
    section = measured["sections"][0]
    labels = section_quantity_labels(section)
    assert sum("砂垫层" in label for label in labels) == 1


@pytest.mark.parametrize("channel_name,networks,expected_line", [
    ("", [], "当前渠道工程"),
    ("", [{"network_id": "network-1", "source_identity": "water_profile", "name": "渠道工程",
           "source_route_name": "透龙寺分支管"}], "透龙寺分支管"),
    ("指定管线", [{"network_id": "network-1", "source_identity": "water_profile",
                  "name": "渠道工程"}], "指定管线"),
])
def test_pending_bore_stays_blank_and_imported_names_stay_text(tmp_path, channel_name, networks, expected_line):
    payload = {"rows": [{"asset_id": "a", "name": "=1+1", "kind": "pipe",
                          "excavation_volume": 4.5}],
               "inputs": {"workbench": {"networks": networks}},
               "excluded_assets": [{"asset_id": "excluded", "name": "范围外隧洞", "kind": "tunnel"}],
               "trenchless_excavation_rows": [{"asset_id": "b", "name": "待补管段", "route_id": "water_profile",
                                               "construction_method": "定向钻", "issue": "缺少有效管径"}]}
    path = tmp_path / "数量.xlsx"
    save_concise_xlsx(payload, path, channel_name=channel_name)
    wb = load_workbook(path, data_only=False)
    try:
        rows = list(wb["分建筑物工程量"].values)
        assert rows[1][0] == "=1+1" and wb["分建筑物工程量"]["A2"].data_type == "s"
        assert rows[2] == ("待补管段", "定向钻", "非开挖洞挖", "m³", None)
        assert len(rows)==3
        assert wb.sheetnames == ["结构形式汇总", "分建筑物工程量", "结构分类汇总", "未计对象"]
        classification, group, total, separator, title, headers, bore = wb["结构分类汇总"].values
        assert classification[0] == "结构分类" and group[0] == "有压管道" and total[0] == "全线合计"
        assert all(value is None for value in separator) and title[0] == "非开挖洞挖明细"
        saved = dict(zip(headers, bore))
        assert saved["线路"] == expected_line
        assert saved["建筑物"] == "待补管段"
        assert saved["计量说明"] == "待补资料：缺少有效管径"
        assert saved["洞挖量（m³）"] is None
        assert wb["未计对象"]["B2"].value == "范围外隧洞"
    finally:
        wb.close()


def test_special_length_materials_export_adopted_quantities_without_soil_basis_subtotals():
    payload = {"rows": [{"asset_id": "a", "name": "跨路段", "kind": "pipe",
                          "excavation_volume": 40., "concrete_volume": 99., "bedding_volume": 12.,
                          "material_quantity_basis": "soil_geometry_reference"}],
               "quantity_items": [{"asset_id": "a", "asset_name": "跨路段", "component_id": "pipe_seat",
                                   "name": "管座", "material": "concrete", "grade": "C20", "unit": "m3",
                                   "measurement_mode": "length", "quantity": 3.},
                                  {"asset_id": "a", "asset_name": "跨路段", "component_id": "bedding",
                                   "name": "垫层", "material": "sand", "unit": "m3", "quantity": 9.}],
               "quantity_scope_issues": [{"asset_id": "a", "name": "跨路段", "scope_category": "joint_waterstop",
                                          "message": "接缝止水尚无实际工程量，请补充"}]}
    records = quantity_records(payload)
    assert [(row[2], row[-1]) for row in records] == [
        ("天然开挖", 40.), ("C20管座", 3.), ("砂垫层", 9.)]


def test_placeholder_buildings_use_station_ranges_and_sand_support_name():
    row={"asset_id":"a","name":"-","kind":"pipe","station_start":120.,"station_end":145.5,
         "excavation_volume":5.}
    asset={**row,"construction":{"pipe_seat":{"enabled":True,"material_role":"bedding","material":"sand"}}}
    payload={"rows":[row],"inputs":{"network":{"assets":[asset]}},"quantity_items":[
        {"asset_id":"a","asset_name":"-","component_id":"bedding","name":"垫层/找平","material":"bedding","unit":"m3","quantity":2.},
        {"asset_id":"a","component_id":"concrete","name":"结构混凝土","unit":"m3","quantity":0.}]}
    records=quantity_records(payload)
    assert all(record[0]=="有压管道 K0+120.000～K0+145.500" for record in records)
    assert [(record[2],record[-1]) for record in records]==[("天然开挖",5.),("砂垫层",2.)]


def test_wrapped_building_names_keep_two_lines_visible_in_excel(tmp_path):
    payload={"rows":[{"asset_id":"a","name":"-","kind":"culvert","source_type":"明渠-圆形",
                      "section_type":"circular_culvert","station_start":120.,"station_end":145.5,
                      "excavation_volume":5.}]}
    path=tmp_path/'长名称.xlsx'
    save_concise_xlsx(payload,path)
    wb=load_workbook(path)
    try:
        sheet=wb['分建筑物工程量']
        assert sheet['A2'].alignment.wrap_text
        assert sheet.row_dimensions[2].height>=34
    finally:wb.close()
