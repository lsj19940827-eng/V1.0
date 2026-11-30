"""Structure-based earthwork outputs preserve source identity and measured totals."""
from copy import deepcopy
import csv
import json
import math

from openpyxl import load_workbook
import pytest

from 土石方计算.io.workbench_drawings import save_xlsx
from 土石方计算.services.structure_quantities import classified_earthwork, structure_category


EARTHWORK = ("excavation_volume", "backfill_volume", "embankment_volume", "total_fill_volume")


@pytest.mark.parametrize("kind,section_type,source_type,expected", [
    ("culvert", "circular_culvert", "明渠-圆形", "明渠-圆形（圆管涵）"),
    ("open_channel", "circular_channel", "明渠-圆形", "明渠-圆形（圆管涵）"),
    ("open_channel", "u_channel", "明渠-U形", "明渠-U形"),
    ("open_channel", "rectangular_channel", "明渠-矩形", "明渠-矩形"),
    ("open_channel", "trapezoidal_channel", "明渠-梯形", "明渠-梯形"),
    ("open_channel", "compound_trapezoidal_channel", "", "明渠-复式梯形"),
    ("culvert", "circular_culvert", "暗涵-圆形", "暗渠"),
    ("culvert", "rectangular_culvert", "暗涵-矩形", "暗渠"),
    ("culvert", "arch_culvert", "暗涵-圆拱直墙型", "暗渠"),
    ("siphon", "circular_siphon", "倒虹吸", "倒虹吸"),
    ("pipe", "circular_culvert", "", "有压管道"),
    ("pressure_pipe", "circular_siphon", "有压管道", "有压管道"),
    ("aqueduct", "aqueduct_u", "渡槽-U形", "渡槽"),
    ("aqueduct", "aqueduct_rectangular", "渡槽-矩形", "渡槽"),
    ("tunnel", "circular_tunnel", "隧洞-圆形", "隧洞"),
    ("tunnel", "horseshoe_tunnel", "隧洞-马蹄形Ⅱ型", "隧洞"),
    ("pit", "rectangular_pit", "", "其他结构"),
])
def test_formal_source_types_are_not_inferred_from_shared_pipe_geometry(kind, section_type, source_type, expected):
    asset = {"asset_id": "A", "kind": kind, "section_type": section_type, "source_type": source_type}
    # Formal saved result rows do not retain the original source_type.
    row = {key: value for key, value in asset.items() if key != "source_type"}
    payload = {"inputs": {"workbench": {"networks": [{"network_id": "R", "assets": [asset]}]}}}
    assert structure_category(payload, row) == expected


def test_duplicate_original_ids_are_resolved_with_their_route():
    assets = [
        {"asset_id": "same", "kind": "culvert", "section_type": "circular_culvert", "source_type": "明渠-圆形"},
        {"asset_id": "same", "kind": "culvert", "section_type": "circular_culvert", "source_type": "暗涵-圆形"},
    ]
    payload = {"inputs": {"workbench": {"networks": [
        {"network_id": route, "assets": [asset]} for route, asset in zip(("R1", "R2"), assets)
    ]}}}
    assert structure_category(payload, {"asset_id": "same", "route_id": "R1", "original_asset_id": "same"}) == "明渠-圆形（圆管涵）"
    assert structure_category(payload, {"asset_id": "R2::same", "route_id": "R2", "original_asset_id": "same"}) == "暗渠"


@pytest.mark.parametrize("parent_kind,parent_type,expected", [
    ("aqueduct", "aqueduct_u", "渡槽"),
    ("pipe", "circular_culvert", "有压管道"),
])
def test_generated_foundation_follows_its_parent_structure(parent_kind, parent_type, expected):
    parent = {"asset_id": "parent", "kind": parent_kind, "section_type": parent_type}
    pit = {"asset_id": "foundation", "kind": "pit", "section_type": "rectangular_pit",
           "generated_aqueduct_foundation": True, "parent_asset_id": "parent", "parent_route_id": "R"}
    payload = {"inputs": {"workbench": {"networks": [{"network_id": "R", "assets": [parent]}], "pits": [pit]}}}
    assert structure_category(payload, pit) == expected


def mixed_result_fixture():
    """Use the saved workbench schema, including measured generated footing pits."""
    sources = [
        ("circle", "culvert", "circular_culvert", "明渠-圆形"),
        ("u", "open_channel", "u_channel", "明渠-U形"),
        ("rect", "open_channel", "rectangular_channel", "明渠-矩形"),
        ("trap", "open_channel", "trapezoidal_channel", "明渠-梯形"),
        ("compound", "open_channel", "compound_trapezoidal_channel", ""),
        ("dark", "culvert", "circular_culvert", "暗涵-圆形"),
        ("siphon", "siphon", "circular_siphon", "倒虹吸"),
        ("pressure", "pipe", "circular_culvert", ""),
        ("aqua", "aqueduct", "aqueduct_u", "渡槽-U形"),
        ("tunnel", "tunnel", "arch_tunnel", "隧洞-圆拱直墙型"),
    ]
    assets, rows = [], []
    for index, (identifier, kind, section_type, source_type) in enumerate(sources, 1):
        asset = {"asset_id": identifier, "name": identifier, "kind": kind,
                 "section_type": section_type, "source_type": source_type,
                 "station_start": index * 10., "station_end": index * 10. + 5.}
        assets.append(asset)
        rows.append({**{key: value for key, value in asset.items() if key != "source_type"},
                     "route_id": "R", "original_asset_id": identifier, "length": 5.25,
                     "excavation_volume": index * 10.1, "backfill_volume": index * 2.1,
                     "embankment_volume": index * .2, "total_fill_volume": index * 2.3})
    # Only the circular culvert has a geological split; missing layer values in
    # other categories must remain blank, and the parent cut must not be added twice.
    rows[0].update(overburden_volume=4., bedrock_volume=6.1)
    pit = {"asset_id": "aqua-foundation", "name": "渡槽扩大基础", "kind": "pit", "section_type": "rectangular_pit",
           "generated_aqueduct_foundation": True, "parent_asset_id": "aqua", "parent_route_id": "R",
           "station_start": -2., "station_end": 2.}
    rows.append({**pit, "route_id": "independent_pits", "original_asset_id": pit["asset_id"],
                 "excavation_volume": 14., "backfill_volume": 9.5,
                 "embankment_volume": 0., "total_fill_volume": 9.5})
    return {"input_hash": "structure-quantity-test", "test_only": True,
            "inputs": {"workbench": {"networks": [{"network_id": "R", "assets": assets}], "pits": [pit]}},
            "rows": rows, "sections": [], "segments": [], "overburden_volume": 4., "bedrock_volume": 6.1,
            "excluded_assets": [{"asset_id": "not-measured", "name": "未计结构", "source_type": "特殊结构",
                                 "reason": "缺少设计输入，数量未计"}],
            **{key: math.fsum(row[key] for row in rows) for key in EARTHWORK}}


def test_classification_totals_count_each_measured_row_once_and_preserve_missing_layers():
    payload = mixed_result_fixture()
    before = deepcopy(payload)
    groups = classified_earthwork(payload, [(key, key) for key in (*EARTHWORK, "overburden_volume", "bedrock_volume")])
    assert payload == before
    assert [group["category"] for group in groups] == [
        "明渠-圆形（圆管涵）", "明渠-U形", "明渠-矩形", "明渠-梯形", "明渠-复式梯形",
        "暗渠", "倒虹吸", "有压管道", "渡槽", "隧洞",
    ]
    assert sum(group["asset_count"] for group in groups) == len(payload["rows"])
    assert sorted(row["asset_id"] for group in groups for row in group["rows"]) == sorted(row["asset_id"] for row in payload["rows"])
    for key in EARTHWORK:
        assert math.fsum(group["totals"][key] for group in groups) == pytest.approx(payload[key])
    aqueduct = next(group for group in groups if group["category"] == "渡槽")
    assert aqueduct["asset_count"] == 2
    assert aqueduct["length"] == pytest.approx(9.25)
    assert aqueduct["totals"]["excavation_volume"] == pytest.approx(104.9)
    assert groups[0]["totals"]["overburden_volume"] == 4.
    assert all(group["totals"]["overburden_volume"] is None for group in groups[1:])


def test_empty_measured_result_does_not_turn_source_or_excluded_objects_into_zero_quantities():
    payload = mixed_result_fixture()
    payload["rows"] = []
    assert classified_earthwork(payload) == []


def _values_by_header(sheet, row):
    return dict(zip((cell.value for cell in sheet[1]), row))


def test_saved_excel_has_a_summary_and_independent_structure_tables(tmp_path):
    payload = mixed_result_fixture()
    before = deepcopy(payload)
    target = tmp_path / "结构分类工程量.xlsx"
    audit = save_xlsx(payload, target)
    assert payload == before and audit["saved_reopened"] and audit["numeric_quantities_verified"]
    saved = load_workbook(target, data_only=True)
    try:
        summary = saved["结构分类汇总"]
        values = list(summary.iter_rows(min_row=2, values_only=True))
        assert len(values) == 11 and values[-1][0] == "全线合计"
        assert values[-1][1] == len(payload["rows"])
        assert values[-1][2] == pytest.approx(56.5)
        total = _values_by_header(summary, values[-1])
        assert total["天然开挖m³"] == pytest.approx(payload["excavation_volume"])
        assert total["总填方m³"] == pytest.approx(payload["total_fill_volume"])
        assert total["覆盖层开挖（简化）m³"] == 4.
        for group in classified_earthwork(payload):
            sheet = saved[group["category"]]
            records = list(sheet.iter_rows(min_row=2, values_only=True))
            assert len(records) == group["asset_count"] + 1
            assert records[-1][0] == "本类小计"
            actual = _values_by_header(sheet, records[-1])
            assert actual["天然开挖m³"] == pytest.approx(group["totals"]["excavation_volume"])
            assert actual["总填方m³"] == pytest.approx(group["totals"]["total_fill_volume"])
            assert sorted(row[1] for row in records[:-1]) == sorted(row["asset_id"] for row in group["rows"])
            if group["category"] != "明渠-圆形（圆管涵）":
                assert actual["覆盖层开挖（简化）m³"] is None
        assert "其他结构" not in saved.sheetnames
        explanation = "\n".join(str(value) for row in saved["计算说明"].iter_rows(values_only=True) for value in row if value is not None)
        assert "未计结构" in explanation and "缺少设计输入" in explanation
        # Existing detail tables continue to carry every original measured row.
        assert saved["分项工程量"].max_row == len(payload["rows"]) + 1
    finally:
        saved.close()


def test_classification_csv_export_dispatch_retains_all_totals_and_scope(tmp_path):
    from 土石方计算.io.section_exporter import METHOD, export_section_result

    payload = mixed_result_fixture()
    payload.update(method=METHOD, status="READY", converged=True)
    payload["inputs"]["accuracy"] = {"overlap_policy": "independent_sections"}
    before = deepcopy(payload)
    target = tmp_path / "结构分类汇总.csv"
    export_section_result(payload, target, table="structure_summary")
    assert payload == before
    with target.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.reader(stream))
    start = next(index for index, row in enumerate(rows) if row and row[0] == "结构分类")
    summary = [dict(zip(rows[start], row)) for row in rows[start + 1:]]
    assert len(summary) == 11 and summary[-1]["结构分类"] == "全线合计"
    assert float(summary[-1]["天然开挖m³"]) == pytest.approx(payload["excavation_volume"])
    assert float(summary[-1]["总填方m³"]) == pytest.approx(payload["total_fill_volume"])
    assert summary[1]["覆盖层开挖（简化）m³"] == ""
    assert any(row and row[0] == "未计对象" and row[1] == "未计结构" for row in rows[:start])
    assert any(row and row[0] == "重叠计量口径" and "不扣除" in row[1] for row in rows[:start])
    audit = json.loads(target.with_suffix(".csv.audit.json").read_text(encoding="utf8"))
    assert audit["table"] == "structure_summary" and audit["record_count"] == 10
    assert audit["saved_record_count_exact"] and audit["structure_totals_verified"]
