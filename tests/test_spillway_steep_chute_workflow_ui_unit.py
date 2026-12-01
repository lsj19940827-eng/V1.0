# -*- coding: utf-8 -*-
"""泄水渠渐进输入、旧工程保值和缺资料提示回归测试。"""

import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")
os.environ.setdefault("CODEX_FORCE_QTEXTBROWSER", "1")
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication

from app_渠系计算前端.spillway_steep_chute.panel import SpillwaySteepChutePanel


@pytest.fixture
def panel():
    """保留应用生命周期，并在每次测试后清理面板。"""
    app = QApplication.instance() or QApplication([])
    widget = SpillwaySteepChutePanel()
    yield widget
    widget.deleteLater()
    app.processEvents()


def test_first_screen_only_has_basic_hydraulic_inputs(panel):
    """首屏保持基本参数，不要求用户先处理入口、尾水和高级系数。"""
    visible_fields = {key for key, field in panel._input_fields.items() if field.isVisibleTo(panel)}
    assert visible_fields == {"design_flow", "channel_width", "side_slope", "chute_length", "bed_slope", "roughness"}
    assert panel.inlet_group.isHidden() and panel.basin_group.isHidden()
    assert panel.advanced_group.is_collapsed()
    assert not panel._check_fields["basin_enabled"].isEnabled()
    assert panel.basin_hint.text() == "仅适用等宽矩形断面"
    params = panel._collect_inputs()
    assert params["inlet_head"] == ""
    assert params["inlet_weir_width"] == ""
    assert params["downstream_tailwater_depth"] == ""
    assert params["n"] == pytest.approx(0.014)
    assert panel.notebook.tabText(panel.notebook.currentIndex()) == "计算结果"


def test_calculate_action_stays_visible_when_advanced_inputs_are_expanded(panel):
    """窄窗口或高缩放下，展开专业参数后计算按钮仍固定可见。"""
    panel.resize(960, 640)
    panel.show()
    panel.advanced_group.set_collapsed(False)
    QApplication.instance().processEvents()
    point = panel.calculate_btn.mapTo(panel, panel.calculate_btn.rect().center())
    assert panel.rect().contains(point)
    assert panel.calculate_btn.isVisible()
    assert panel.calculate_btn.parentWidget() is panel._action_bar


@pytest.mark.parametrize("slope", ["0.02", "1:50", "1：50", "2%", "2％"])
def test_common_slope_formats_have_identical_calculation_and_preserve_raw_input(panel, slope):
    """坡度快捷写法等价，保存工程仍保留用户熟悉的原始写法。"""
    panel._input_fields["bed_slope"].setText(slope)
    assert panel._collect_inputs()["i"] == pytest.approx(0.02)
    state = panel.to_project_dict()
    assert state["cases"][0]["bed_slope"] == slope
    panel.from_project_dict(state)
    assert panel._input_fields["bed_slope"].text() == slope
    assert panel._collect_inputs()["i"] == pytest.approx(0.02)


def test_rectangle_hides_side_slope_without_erasing_trapezoid_value(panel):
    """矩形仅省去不适用的输入，切回梯形仍保留原边坡。"""
    panel._input_fields["side_slope"].setText("2.3")
    panel._combo_fields["section_type"].setCurrentText("矩形")
    assert panel._input_fields["side_slope"].isHidden()
    assert panel._collect_inputs()["m"] == 0.0
    panel._combo_fields["section_type"].setCurrentText("梯形")
    assert panel._input_fields["side_slope"].text() == "2.3"
    assert panel._collect_inputs()["m"] == pytest.approx(2.3)


def test_mode_and_collapse_keep_custom_values_and_result(panel):
    """界面收拢不改算例参数，也不让已算成果无故失效。"""
    panel.from_project_dict({"input_params": {
        "section_type": "rectangular", "design_flow": 8.0,
        "alpha_profile": 1.07, "inlet_weir_width": 2.0, "inlet_head": 1.4,
        "contraction_coefficient": 0.87, "weir_coefficient": 0.41,
        "downstream_tailwater_depth": 1.9,
        "control_depth_mode": "manual", "start_depth": 0.8,
    }})
    original = panel._collect_inputs()
    result = {"success": True, "summary": {"末端水深": 0.6}}
    panel.current_result = result
    panel.advanced_group.set_collapsed(False)
    panel.advanced_group.set_collapsed(True)
    collected = panel._collect_inputs()
    for key in ("alpha_profile", "contraction_coefficient", "weir_coefficient", "downstream_tailwater_depth", "start_depth", "control_depth_mode", "section_type"):
        assert collected[key] == original[key]
    assert collected["contraction_coefficient"] == pytest.approx(0.87)
    assert collected["start_depth"] == pytest.approx(0.8)
    assert panel.current_result is result


def test_legacy_special_control_and_optional_data_are_visible(panel):
    """旧工程的决定性边界条件自动展开，用户可直接核对。"""
    panel.from_project_dict({"input_params": {
        "profile_mode": "LENGTH_BY_TWO_DEPTHS", "control_depth_mode": "inlet_control",
        "inlet_control_depth": 1.5, "end_depth": 1.2,
        "inlet_head": 2.5, "inlet_weir_width": 1.5,
        "downstream_tailwater_depth": 1.0, "inlet_contraction_coefficient": 0.91,
    }})
    assert not panel.inlet_group.isHidden()
    assert panel.basin_group.isHidden()
    assert not panel.advanced_group.is_collapsed()
    assert panel._input_fields["manual_start_depth"].text() == "1.5"
    assert not panel._input_fields["end_depth"].isHidden()
    inputs = panel._collect_inputs()
    assert inputs["profile_mode"] == "LENGTH_BY_TWO_DEPTHS"
    assert inputs["control_depth_mode"] == "manual"
    assert inputs["start_depth"] == pytest.approx(1.5)
    assert inputs["contraction_coefficient"] == pytest.approx(0.91)


def test_new_case_does_not_inherit_optional_values_from_previous_case(panel):
    """缺字段的旧工况使用其默认值，不继承另一个工况的尾水和系数。"""
    panel._cases = [
        {**panel._default_case(), "downstream_tailwater_depth": 2.4, "alpha_profile": 1.03},
        {"design_flow": 12.0, "channel_width": 3.0},
    ]
    panel._load_case(0)
    panel._load_case(1)
    params = panel._collect_inputs()
    assert params["downstream_tailwater_depth"] == ""
    assert params["alpha_profile"] == pytest.approx(1.1)


def test_incomplete_inlet_data_asks_for_missing_partner(panel):
    """入口资料不完整时给出明确补齐提示，不偷偷使用演示入口宽度。"""
    panel._input_fields["inlet_head"].setText("1.8")
    assert panel._collect_inputs()["inlet_head"] == ""
    panel._check_fields["inlet_enabled"].setChecked(True)
    with pytest.raises(ValueError, match="入口宽度和堰上总水头"):
        panel._collect_inputs()


def test_selected_control_requires_depth_instead_of_falling_back_to_critical(panel):
    """用户已选择人工边界时，缺深度不能悄悄按临界深度计算。"""
    panel._combo_fields["control_depth_mode_label"].setCurrentText("手动指定")
    with pytest.raises(ValueError, match="控制水深"):
        panel._collect_inputs()


def test_teaching_example_replaces_prior_boundaries_and_tracks_critical_depth(panel):
    """从按钮载入算例，修改流量后按新临界水深起算。"""
    panel._combo_fields["control_depth_mode_label"].setCurrentText("手动指定")
    panel._input_fields["manual_start_depth"].setText("2.5")
    panel._input_fields["downstream_tailwater_depth"].setText("5.0")
    panel.load_example_btn.click()
    params = panel._collect_inputs()
    assert params["start_depth"] == ""
    assert params["control_depth_mode"] == "critical_depth"
    assert params["downstream_tailwater_depth"] == ""
    assert params["inlet_head"] == ""

    panel.calculate_btn.click()
    assert panel.current_result["start_control"]["depth_m"] == pytest.approx(1.788, abs=0.0005)

    panel._input_fields["design_flow"].setText("5")
    panel.calculate_btn.click()
    result = panel.current_result
    assert result["success"] and result["profile"]["available"]
    assert result["start_control"]["mode"] == "critical_depth"
    assert result["start_control"]["depth_m"] == pytest.approx(result["hydraulic"]["critical_depth_m"], abs=1e-6)
    assert result["profile"]["end_depth_m"] == pytest.approx(0.5747, abs=0.0001)


def test_disabled_optional_drafts_roundtrip_and_shape_changes(panel):
    panel._combo_fields["section_type"].setCurrentText("矩形")
    panel._check_fields["basin_enabled"].setChecked(True)
    with pytest.raises(ValueError, match="下游尾水深"):
        panel._collect_inputs()
    panel._input_fields["downstream_tailwater_depth"].setText("3.1")
    panel._combo_fields["section_type"].setCurrentText("梯形")
    assert not panel._check_fields["basin_enabled"].isChecked()
    panel._check_fields["inlet_enabled"].setChecked(True)
    panel._input_fields["inlet_head"].setText("尚未填完")
    panel._check_fields["inlet_enabled"].setChecked(False)

    panel.from_project_dict(panel.to_project_dict())
    panel.calculate()
    assert panel.current_result["success"]
    assert "入口过流" not in panel.result_text.toPlainText()
    assert "消力池" not in panel.result_text.toPlainText()
    assert panel._input_fields["inlet_head"].text() == "尚未填完"
    assert panel._input_fields["downstream_tailwater_depth"].text() == "3.1"


def test_slope_source_is_visible_together_with_its_active_input(panel):
    panel.resize(820, 530)
    panel.show()
    selector = panel._combo_fields["slope_input_mode_label"]
    assert [selector.itemText(i) for i in range(selector.count())] == ["按底坡", "按落差"]
    neighbour = panel._input_fields["roughness"]
    length = panel._input_fields["chute_length"]
    for mode, key in (("按底坡", "bed_slope"), ("按落差", "bed_drop")):
        selector.setCurrentText(mode)
        QApplication.instance().processEvents()
        edit = panel._input_fields[key]
        assert edit.isVisible()
        assert edit.mapTo(panel, edit.rect().topLeft()).x() == neighbour.mapTo(panel, neighbour.rect().topLeft()).x()
        assert edit.mapTo(panel, edit.rect().topLeft()).x() == length.mapTo(panel, length.rect().topLeft()).x()
        assert selector.mapTo(panel, selector.rect().topRight()).x() == neighbour.mapTo(panel, neighbour.rect().topRight()).x()
        assert edit.width() >= edit.fontMetrics().horizontalAdvance("1:50") + 12
    panel._input_fields["bed_slope"].setText("未填完")
    panel._input_fields["bed_drop"].setText("1.6")
    assert panel._input_fields["bed_drop"].isVisibleTo(panel)
    assert panel._input_fields["bed_slope"].isHidden()
    assert panel.advanced_group.is_collapsed()
    assert panel._collect_inputs()["i"] == pytest.approx(0.02)


@pytest.mark.parametrize(("old_mode", "expected", "slope"), [
    ("直接输入底坡", "按底坡", 0.025),
    ("按落差和长度计算", "按落差", 0.02),
])
def test_old_slope_modes_restore_both_inputs_and_round_trip(panel, old_mode, expected, slope):
    panel.from_project_dict({"cases": [{"slope_input_mode_label": old_mode, "bed_slope": "1:40",
                                        "bed_drop": "1.6", "chute_length": "80"}]})
    assert panel._collect_inputs()["i"] == pytest.approx(slope)
    assert panel._combo_fields["slope_input_mode_label"].currentText() == expected
    saved = panel.to_project_dict()
    assert saved["cases"][0]["slope_input_mode_label"] == expected
    panel.from_project_dict(saved)
    assert panel._input_fields["bed_slope"].text() == "1:40"
    assert panel._input_fields["bed_drop"].text() == "1.6"
    assert panel._collect_inputs()["i"] == pytest.approx(slope)


def test_legacy_slope_alias_takes_precedence_over_an_inactive_drop_draft(panel):
    panel.from_project_dict({"input_params": {"i": 0.03, "L": 80, "bed_drop": 1.6}})
    assert panel._combo_fields["slope_input_mode_label"].currentText() == "按底坡"
    assert panel._collect_inputs()["i"] == pytest.approx(0.03)


def test_partial_water_profile_keeps_intermediate_points_out_of_results(panel):
    result = {
        "success": True, "summary": {"坡型": "陡坡"},
        "profile": {"available": False, "points": [{"x": 0, "depth": 1.0}]},
        "case_result": {"max_velocity_ms": 4.1, "max_froude": 1.2},
        "aeration_and_sidewall": {"recommended_sidewall_height_m": 0},
    }
    panel.from_project_dict({"current_result": result})
    assert panel.profile_table.rowCount() == 0
    assert not panel.profile_fig.axes[0].lines
    hydraulic, _ = panel._comparison_rows()
    assert hydraulic[0]["profile_type"] == "陡坡"
    assert hydraulic[0]["max_velocity"] is None
    assert hydraulic[0]["sidewall_height"] is None


def test_optional_results_follow_selected_case_including_valid_zero_pool_depth(panel, monkeypatch):
    panel._add_case()
    panel._combo_fields["section_type"].setCurrentText("矩形")
    panel._input_fields["channel_width"].setText("3.0")
    panel._check_fields["basin_enabled"].setChecked(True)
    panel._input_fields["downstream_tailwater_depth"].setText("10.0")
    panel._check_fields["inlet_enabled"].setChecked(True)
    panel._input_fields["inlet_weir_width"].setText("3.0")
    panel._input_fields["inlet_head"].setText("3.0")
    panel.calculate()
    assert panel.current_result["success"]
    assert "入口过流能力校核" in panel.result_text.toPlainText()
    assert "消力池与出口整流初拟" in panel.result_text.toPlainText()
    assert panel.profile_table.rowCount() > 1
    hydraulic, basin = panel._comparison_rows()
    assert len(hydraulic) == 2
    assert len(basin) == 1
    assert basin[0]["pool_depth"] == 0
    assert panel.comparison_layout_table.item(0, 2).text() == "0.000"
    dialogs = []
    monkeypatch.setattr(panel, "_show_result_dialog", lambda title, content, note="": dialogs.append((title, content, note)))
    panel.multi_flow_btn.click()
    assert dialogs[0][1].rowCount() == len(panel.current_result["multi_flow_control"]["cases"])
    assert dialogs[0][1].rowCount() > 10
    assert "同一尾水深" in dialogs[0][2] and "10.000 m" in dialogs[0][2]
    panel.formula_btn.click()
    text = dialogs[1][1].toPlainText()
    assert "1+8Fr" in text
    assert "消力池与出口整流初拟" in text
    panel._result_case_nav.case_requested.emit(0)
    assert panel._current_case_idx == 0
    assert "消力池" not in panel.result_text.toPlainText()
    assert panel.multi_flow_btn.isHidden()


@pytest.mark.parametrize("index,title", [(0, "计算结果"), (1, "计算结果"), (2, "沿程水面线"),
                                         (3, "纵断面图"), (4, "计算结果"), (5, "工况对比")])
def test_saved_tab_migrates_by_purpose_and_roundtrips(panel, index, title):
    panel.from_project_dict({"notebook_idx": index})
    assert panel.notebook.tabText(panel.notebook.currentIndex()) == title
    state = panel.to_project_dict()
    panel.reset_to_default()
    panel.from_project_dict(state)
    assert panel.notebook.tabText(panel.notebook.currentIndex()) == title
