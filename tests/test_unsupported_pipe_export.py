"""Automatic suspended ranges are separate from measured quantities in XLSX."""
from copy import deepcopy

from openpyxl import load_workbook
import pytest

from test_network_section_exports import payload_fixture
from 土石方计算.io.concise_quantities import save_concise_xlsx
from 土石方计算.io.section_exporter import export_section_result
from 土石方计算.io.unsupported_range_tables import HEADERS, unsupported_range_rows
from 土石方计算.io.workbench_drawings import save_xlsx


def automatic_range(route, start, end, *, name="相同管段", source="same-source"):
    return {"code": "automatic_unsupported_pipe_range", "reason": "管道悬空",
            "route_id": route, "source_asset_id": source, "asset_id": source,
            "name": name, "station_start": start, "station_end": end,
            "length_m": end - start, "scope_status": "automatic_excluded_interval"}


def with_unsupported_ranges():
    payload = payload_fixture()
    first = automatic_range("line-a", 20., 25.125)
    payload["excluded_assets"] = [first, automatic_range("line-b", 20., 25.125),
        automatic_range("line-a", 30.5, 35.25), deepcopy(first),
        {"code": "user_excluded_structure", "name": "其他范围", "station_start": 40., "station_end": 50.}]
    payload["inputs"]["workbench"] = {
        "networks": [{"network_id": "line-a", "name": "甲线路", "assets": []},
                     {"network_id": "line-b", "name": "乙线路", "assets": []}],
        "excluded": [deepcopy(first)],
    }
    return payload


def test_saved_ranges_have_typed_chainages_cached_total_and_live_sum(tmp_path):
    source = with_unsupported_ranges()
    before = deepcopy(source)
    target = tmp_path / "工程量.xlsx"
    audit = save_concise_xlsx(source, target)
    assert source == before
    assert audit["unsupported_range_count"] == 3
    assert audit["unsupported_length_total_m"] == 15.
    assert audit["unsupported_ranges_saved_verified"]
    saved = load_workbook(target, data_only=True)
    try:
        sheet = saved["悬空区段"]
        assert tuple(cell.value for cell in sheet[1]) == HEADERS
        rows = list(sheet.iter_rows(min_row=2, max_row=4, values_only=True))
        assert rows == [("甲线路", "相同管段", 20., 25.125, 5.125),
                        ("甲线路", "相同管段", 30.5, 35.25, 4.75),
                        ("乙线路", "相同管段", 20., 25.125, 5.125)]
        assert all(isinstance(value, (int, float)) for row in rows for value in row[2:])
        assert sheet["A5"].value == "合计" and sheet["E5"].value == 15.
        assert sheet.max_row == 5
        assert sheet.auto_filter.ref == "A1:E4" and sheet.freeze_panes == "A2"
        text = " ".join(str(cell.value or "") for row in sheet for cell in row)
        assert all(word not in text for word in ("仅供", "待复核", "须", "未能确认", "免责声明", "警告"))
        quantity_sheet = saved["分建筑物工程量"]
        assert "相同管段" not in str(list(quantity_sheet.values))
        cut = sum(row[-1] for row in list(quantity_sheet.values)[1:] if row[2] == "天然开挖")
        assert cut == source["excavation_volume"]
    finally:
        saved.close()
    formulas = load_workbook(target, read_only=True, data_only=False)
    try:
        assert formulas["悬空区段"]["E5"].value == "=SUM(E2:E4)"
    finally:
        formulas.close()
    # Re-exporting a snapshot must not accumulate an extra sheet or range.
    assert save_concise_xlsx(source, target)["unsupported_range_count"] == 3
    repeated = load_workbook(target, read_only=True, data_only=True)
    try:
        assert repeated.sheetnames.count("悬空区段") == 1
        assert repeated["悬空区段"].max_row == 5
    finally:
        repeated.close()


@pytest.mark.parametrize("writer", [save_concise_xlsx, save_xlsx])
def test_no_automatic_ranges_omits_suspended_schedule(tmp_path, writer):
    source = payload_fixture()
    target = tmp_path / "历史工程量.xlsx"
    audit = writer(source, target)
    saved = load_workbook(target, read_only=True, data_only=True)
    try:
        names = saved.sheetnames
        assert "悬空区段" not in names
        if writer is save_concise_xlsx:
            assert names == ["结构形式汇总", "分建筑物工程量", "结构分类汇总"]
        else:
            assert names[0] == "工程量汇总"
            assert saved["分项工程量"].max_row == len(source["rows"]) + 1
        assert "unsupported_range_count" not in audit
    finally:
        saved.close()


def test_duplicate_line_names_remain_distinct_and_imported_names_stay_text(tmp_path):
    source = with_unsupported_ranges()
    for line in source["inputs"]["workbench"]["networks"]:
        line["name"] = "同名线路"
    source["excluded_assets"][0]["name"] = "=1+1"
    source["inputs"]["workbench"]["excluded"][0]["name"] = "=1+1"
    rows = unsupported_range_rows(source)
    assert len(rows) == 3
    assert rows[0][0] == "同名线路（line-a）" and rows[-1][0] == "同名线路（line-b）"
    target = tmp_path / "文本.xlsx"
    save_concise_xlsx(source, target)
    saved = load_workbook(target, data_only=False)
    try:
        assert saved["悬空区段"]["B2"].value == "=1+1"
        assert saved["悬空区段"]["B2"].data_type == "s"
    finally:
        saved.close()


def test_recalculation_uses_current_result_and_clears_old_input_ranges(tmp_path):
    source = with_unsupported_ranges()
    source["excluded_assets"] = [automatic_range("line-a", 60., 64.)]
    target = tmp_path / "重算.xlsx"
    assert save_concise_xlsx(source, target)["unsupported_range_count"] == 1
    saved = load_workbook(target, data_only=True)
    try:
        assert saved["悬空区段"]["C2"].value == 60.
        assert saved["悬空区段"]["E3"].value == 4.
    finally:
        saved.close()
    source["excluded_assets"] = []
    assert "unsupported_range_count" not in save_concise_xlsx(source, target)
    cleared = load_workbook(target, read_only=True, data_only=True)
    try:
        assert "悬空区段" not in cleared.sheetnames
    finally:
        cleared.close()


@pytest.mark.parametrize("table", [None, "assets", "detailed", "sections", "segments", "structure_summary"])
def test_public_excel_export_has_one_format_for_every_table_parameter(tmp_path, monkeypatch, table):
    from 土石方计算.io import workbench_drawings

    source = with_unsupported_ranges()
    monkeypatch.setattr(workbench_drawings, "save_xlsx", lambda *_a, **_kw: pytest.fail("legacy workbook route selected"))
    target = tmp_path / "统一工程量.xlsx"
    export_section_result(source, target, table=table)
    saved = load_workbook(target, read_only=True, data_only=True)
    try:
        assert saved.sheetnames == ["结构形式汇总", "分建筑物工程量", "结构分类汇总", "未计对象", "悬空区段"]
        assert saved["悬空区段"]["E5"].value == 15.
        assert sum(row[-1] for row in list(saved["分建筑物工程量"].values)[1:] if row[2] == "天然开挖") == source["excavation_volume"]
    finally:
        saved.close()


def test_legacy_internal_workbook_does_not_implement_a_second_suspended_schedule(tmp_path):
    target = tmp_path / "内部兼容表.xlsx"
    save_xlsx(with_unsupported_ranges(), target)
    saved = load_workbook(target, read_only=True, data_only=True)
    try:
        assert "悬空区段" not in saved.sheetnames
        assert "分项工程量" in saved.sheetnames
    finally:
        saved.close()


@pytest.mark.parametrize("start,end", [(float("nan"), 20.), (10., float("inf")), (20., 10.)])
def test_invalid_automatic_range_cannot_disappear_from_export(start, end):
    with pytest.raises(ValueError, match="悬空区段"):
        unsupported_range_rows({"excluded_assets": [automatic_range("a", start, end)]})
