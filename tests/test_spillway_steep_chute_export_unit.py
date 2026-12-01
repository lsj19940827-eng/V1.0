# -*- coding: utf-8 -*-
"""独立计算成果的表式、工程数值及旧成果兼容。"""

import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from docx import Document
from docx.oxml.ns import qn
from openpyxl import load_workbook

from app_渠系计算前端.spillway_steep_chute.report_export import (
    export_spillway_steep_chute_excel,
    export_spillway_steep_chute_word,
)
from calc_渠系计算算法内核.泄水渠与陡坡设计 import quick_calculate_spillway_steep_chute
from version import APP_VERSION


def _result(**options):
    data = dict(project_name="泄水渠一段", section_type="trapezoidal", Q=20.0, b=1.0, m=1.5,
                i=0.02, n=0.014, L=80.0, start_station=325.5, inlet_enabled=False, basin_enabled=False)
    data.update(options)
    result = quick_calculate_spillway_steep_chute(data)
    assert result["success"]
    return result


def _rectangular_result(**options):
    params = dict(section_type="rectangular", Q=10.0, b=2.0, m=0.0, inlet_enabled=True,
                  inlet_weir_width=1.0, inlet_head=2.3, inlet_connection_type="扭曲面连接", basin_enabled=True,
                  downstream_tailwater_depth=6.0, flow_cases=[5.0, 10.0])
    return _result(**(params | options))


def _word_text(doc):
    return "\n".join([p.text for p in doc.paragraphs]
                     + [cell.text for table in doc.tables for row in table.rows for cell in row.cells])


def _excel_text(wb):
    return "\n".join(str(value) for sheet in wb for row in sheet.values for value in row if value is not None)


def test_default_exports_core_results_actual_stations_and_four_formulas(tmp_path):
    result = _result()
    wb = load_workbook(export_spillway_steep_chute_excel(tmp_path / "默认.xlsx", result))
    doc = Document(export_spillway_steep_chute_word(tmp_path / "默认.docx", result))
    assert wb.sheetnames == ["结果汇总", "沿程水面线", "计算校核与公式"]
    assert wb["沿程水面线"]["A2"].value == 325.5
    assert wb["沿程水面线"]["A2"].number_format == "0.000"
    summary = dict(list(wb["结果汇总"].values)[1:])
    assert summary["工程名称"] == "泄水渠一段"
    assert summary["末端水深"] == round(result["profile"]["end_depth_m"], 3)
    end_depth = next(row[1] for row in wb["结果汇总"].rows if row[0].value == "末端水深")
    assert end_depth.data_type == "n" and end_depth.number_format == '0.000" m"'
    formulas = [row[0] for row in wb["计算校核与公式"].values][1:]
    assert formulas == ["断面水深与坡型", "沿程水面线", "掺气水深与侧墙高度", "理论水跃"]
    for text in (_word_text(doc), _excel_text(wb)):
        assert "水跃" in text and "R=A/χ" in text and "M(h₁)=M(h₂)" in text
        assert "跃后共轭水深" in text
        for obsolete in ("表3轻量接口", "PRD", "消力池", "待补尾水", "入口过流", "未校核", "多流量控制", "风险提示"):
            assert obsolete not in text
    headings = [p.text for p in doc.paragraphs]
    assert headings.index("结果汇总") < headings.index("沿程水面线") < headings.index("计算公式与依据")


def test_optional_exports_include_only_respective_cases_and_preserve_zero(tmp_path):
    plain = _result()
    check = _rectangular_result()
    result = {"export_cases": [{"label": "梯形甲", "result": plain}, {"label": "矩形乙", "result": check}]}
    wb = load_workbook(export_spillway_steep_chute_excel(tmp_path / "比选.xlsx", result))
    assert wb.sheetnames == ["结果汇总", "沿程水面线", "计算校核与公式", "多流量消能比选"]
    assert "同一尾水深 6.000 m" in wb["多流量消能比选"]["A1"].value
    rows = list(wb["多流量消能比选"].values)[2:]
    assert len(rows) == 2 and all(row[0] == "矩形乙" for row in rows)
    assert any(row[-2] == 0.0 for row in rows)
    assert rows[0][2] == 5.0
    assert list(wb["计算校核与公式"].values)[0][0] == "工况"
    for sheet_name in ("结果汇总", "计算校核与公式"):
        assert "消力池" not in str([row for row in wb[sheet_name].values if row[0] == "梯形甲"])
    formula_text = str(list(wb["计算校核与公式"].values))
    assert "N.2.5" in formula_text and "μ=" in formula_text and "η=" in formula_text
    doc = Document(export_spillway_steep_chute_word(tmp_path / "比选.docx", result))
    text = _word_text(doc)
    for expected in ("梯形甲", "矩形乙", "入口过流能力", "多流量消能比选", "建议消力池深度", "0.000 m"):
        assert expected in text
    for exported in (text, _excel_text(wb)):
        for symbol in ("hb=", "Fb=", "bc=", "0.474-0.018bc/H₀", "hs=", "αₑ", "h₂"):
            assert symbol in exported
        assert not any(old in exported for old in ("b_c", "h_s", "F_b", "h_b", "H_0", "hₛ"))
    assert [p.text for p in doc.paragraphs].count("多流量消能比选") == 1


def test_legacy_result_does_not_export_placeholders_or_old_interface_messages(tmp_path):
    result = _result()
    result["input_params"].pop("inlet_enabled", None)
    result["input_params"].pop("basin_enabled", None)
    result["summary"].update({"消力池计算状态": "需专项设计", "布置校核状态": "存在待核条件", "入口过流能力比": "未校核"})
    result["checks"].append({"name": "底坡范围", "passed": None, "message": "固定0.35阈值"})
    result["risks"].append("已计算同断面理论共轭水深。补充下游尾水深后可判断衔接。")
    result["water_profile_export"] = {"说明": "表3轻量接口旧开发文字"}
    text = _excel_text(load_workbook(export_spillway_steep_chute_excel(tmp_path / "历史.xlsx", result)))
    assert "跃后共轭水深" in text
    for obsolete in ("存在待核条件", "需专项设计", "固定0.35阈值", "补充下游尾水深", "表3轻量接口", "未校核"):
        assert obsolete not in text


def test_basin_without_multi_flow_results_has_no_comparison_sheet(tmp_path):
    result = _rectangular_result(flow_cases=[])
    wb = load_workbook(export_spillway_steep_chute_excel(tmp_path / "单池.xlsx", result))
    assert "建议消力池长度" in _excel_text(wb)
    assert "多流量消能比选" not in wb.sheetnames


def test_per_flow_tailwater_and_incomplete_calculation_have_visible_outcomes(tmp_path):
    result = _rectangular_result(flow_cases=[{"Q": 5, "hs": 0.0}, {"Q": 10}])
    wb = load_workbook(export_spillway_steep_chute_excel(tmp_path / "分级尾水.xlsx", result))
    note, _, dry, missing = list(wb["多流量消能比选"].values)
    assert "对应的尾水深" in note[0] and "1/2" in note[0]
    assert dry[4] == 0.0 and dry[-1] == "已计算"
    assert missing[4] is None and missing[-1] == "缺尾水深"


def test_failed_case_keeps_error_in_multi_case_report(tmp_path):
    bad = quick_calculate_spillway_steep_chute({"Q": 0})
    result = SimpleNamespace(export_cases=[{"label": "已算", "result": _result()},
                                           SimpleNamespace(label="输入错误", result=bad)])
    wb = load_workbook(export_spillway_steep_chute_excel(tmp_path / "混合成果.xlsx", result))
    assert any(row == ("输入错误", "原因", bad["errors"][0]) for row in wb["结果汇总"].values)
    assert all(row[1] == "计算失败" for row in wb["计算校核与公式"].values if row[0] == "输入错误")
    doc = Document(export_spillway_steep_chute_word(tmp_path / "混合成果.docx", result))
    assert bad["errors"][0] in _word_text(doc)
    assert [p.text for p in doc.paragraphs].count("计算公式与依据") == 1


def test_word_keeps_standard_report_template_meta_and_plain_tables(tmp_path):
    meta = SimpleNamespace(project_name="东干渠工程", design_stage="施工图", product_level="二级",
                           record_number="SF-001", specialty="水工", calculator="张三")
    doc = Document(export_spillway_steep_chute_word(tmp_path / "项目信息.docx", _result(), meta=meta,
                  calc_purpose="复核泄水渠设计成果", references=["《测试规范》"]))
    text = _word_text(doc)
    for expected in ("东干渠工程", "复核泄水渠设计成果", "《测试规范》", "工程阶段产品运行卡",
                     "强制性标准条文执行情况校审检查表", f"渠系建筑物水力计算系统 V{APP_VERSION}"):
        assert expected in text
    for table in doc.tables:
        assert table.style.name == "Table Grid"
        assert table._tbl.xpath('./w:tblPr/w:tblBorders/w:insideV[@w:val="single"]')
        for shading in table._tbl.xpath('.//w:shd'):
            assert shading.get(qn("w:val")) == "nil"
            assert shading.get(qn("w:fill")) is None
        for color in table._tbl.xpath('.//w:rPr/w:color'):
            assert color.get(qn("w:val")) == "000000"
