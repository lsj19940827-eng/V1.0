"""The standard quantity workbook keeps terrain gaps and suspension distinct."""
from copy import deepcopy

from openpyxl import load_workbook

from test_unsupported_pipe_export import automatic_range, with_unsupported_ranges
from 土石方计算.io.concise_quantities import save_concise_xlsx
from 土石方计算.io.section_exporter import export_section_result
from 土石方计算.io.unsupported_range_tables import HEADERS, TERRAIN_GAP_SHEET
from 土石方计算.services.unmeasured_terrain_scope import AUTOMATIC_TERRAIN_GAP_CODE


def terrain_gap(route, start, end, **kwargs):
    return {**automatic_range(route, start, end, **kwargs),
            "code": AUTOMATIC_TERRAIN_GAP_CODE, "reason": "地形缺测"}


def test_same_workbook_saves_both_calculation_schedules(tmp_path):
    result = with_unsupported_ranges()
    result["excluded_assets"].extend([
        terrain_gap("line-a", 40., 50.125, name="=1+1"),
        terrain_gap("line-b", 40., 50.125),
        terrain_gap("line-a", 60., 60.75),
    ])
    before = deepcopy(result)
    target = tmp_path / "工程量.xlsx"
    export_section_result(result, target)
    assert result == before

    values = load_workbook(target, data_only=True)
    formulas = load_workbook(target, data_only=False)
    try:
        assert values.sheetnames == [
            "结构形式汇总", "分建筑物工程量", "结构分类汇总", "未计对象", "悬空区段", TERRAIN_GAP_SHEET,
        ]
        table = values[TERRAIN_GAP_SHEET]
        assert tuple(cell.value for cell in table[1]) == (*HEADERS, "原因")
        assert list(table.values)[1:] == [
            ("甲线路", "=1+1", 40., 50.125, 10.125, "地形缺测"),
            ("甲线路", "相同管段", 60., 60.75, .75, "地形缺测"),
            ("乙线路", "相同管段", 40., 50.125, 10.125, "地形缺测"),
            ("合计", None, None, None, 21., None),
        ]
        assert table["B2"].data_type == "s"
        assert table.freeze_panes == "A2"
        assert table["E5"].data_type == "n"
        assert values["悬空区段"]["E5"].value == 15.
        assert formulas[TERRAIN_GAP_SHEET]["E5"].value == "=SUM(E2:E4)"
        assert formulas["悬空区段"]["E5"].value == "=SUM(E2:E4)"
    finally:
        values.close()
        formulas.close()


def test_saved_ranges_use_source_channel_and_structure_without_changing_scope(tmp_path):
    result = with_unsupported_ranges()
    result["excluded_assets"] = [
        {**automatic_range("line-a", 20., 25., name="-"), "section_type": "circular_culvert", "kind": "culvert"},
        {**terrain_gap("line-a", 40., 45., name="—"), "source_asset_ref": "historical-gap"},
        {**automatic_range("line-b", 20., 25., name="背水沟涵"), "section_type": "circular_culvert", "kind": "culvert"},
    ]
    workbench = result["inputs"]["workbench"]
    workbench["networks"][0].update(name="当前渠道工程", source={"kind": "water_profile_panel"})
    workbench["terrain_unmeasured_ranges"] = {"source_assets": [{
        "source_asset_ref": "historical-gap",
        "asset": {"name": "-", "kind": "culvert", "section_type": "rectangular_culvert"},
    }]}
    before = deepcopy(result)
    path = tmp_path / "工程量.xlsx"
    export_section_result(result, path, channel_name="马鹏支渠")

    with path.open("rb") as stream:
        saved = load_workbook(stream, read_only=True, data_only=True)
        try:
            assert list(saved["悬空区段"].values)[1:-1] == [
                ("马鹏支渠", "圆管涵", 20., 25., 5.),
                ("乙线路", "背水沟涵", 20., 25., 5.),
            ]
            assert list(saved[TERRAIN_GAP_SHEET].values)[1] == ("马鹏支渠", "矩形暗涵", 40., 45., 5., "地形缺测")
        finally:
            saved.close()
    assert result == before


def test_recalculation_drops_terrain_gap_sheet_when_scope_is_filled(tmp_path):
    result = with_unsupported_ranges()
    resolved_gap = terrain_gap("line-a", 40., 50.)
    result["inputs"]["workbench"]["excluded"].append(resolved_gap)
    result["excluded_assets"].append(deepcopy(resolved_gap))
    target = tmp_path / "工程量.xlsx"
    audit = save_concise_xlsx(result, target)
    assert audit["terrain_unmeasured_range_count"] == 1
    assert audit["terrain_unmeasured_length_total_m"] == 10.
    assert audit["terrain_unmeasured_ranges_saved_verified"]

    result["excluded_assets"].pop()
    audit = save_concise_xlsx(result, target)
    assert "terrain_unmeasured_range_count" not in audit
    saved = load_workbook(target, read_only=True, data_only=True)
    try:
        assert TERRAIN_GAP_SHEET not in saved.sheetnames
        assert saved["悬空区段"]["E5"].value == 15.
    finally:
        saved.close()
