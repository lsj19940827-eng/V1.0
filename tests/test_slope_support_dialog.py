"""Real support form flows: adopt, reuse, clear, validate and cancel."""
from copy import deepcopy
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QPushButton

from app_渠系计算前端.earthwork.slope_support_dialog import SlopeSupportDialog
from 土石方计算.services.slope_support_quantities import calculate_slope_support_quantities


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def dialogs(app):
    opened = []

    def create(source=None, **options):
        dialog = SlopeSupportDialog(source or {"networks": []}, **options)
        dialog.show(); app.processEvents()
        opened.append(dialog)
        return dialog

    yield create
    for dialog in opened:
        dialog.reject(); dialog.deleteLater()
    app.processEvents()


def click(dialog, text):
    button = next(button for button in dialog.findChildren(QPushButton) if button.text() == text)
    QTest.mouseClick(button, Qt.LeftButton)
    QApplication.processEvents()


def adopt(dialog):
    buttons = dialog.findChild(QDialogButtonBox)
    QTest.mouseClick(buttons.button(QDialogButtonBox.Ok), Qt.LeftButton)
    QApplication.processEvents()


def set_rate(dialog, component_id, value, *, unit=None):
    index = next(row for row in range(dialog.rates_table.rowCount())
                 if dialog.rates_table.item(row, 5).text() == component_id)
    dialog.rates_table.item(index, 4).setText(str(value))
    if unit:
        choice = dialog.rates_table.cellWidget(index, 3)
        choice.setCurrentIndex(choice.findData(unit))


def quantities(dialog):
    report = calculate_slope_support_quantities(dialog.updated_inputs)
    totals = {}
    for item in report["quantity_items"]:
        key = item["support_component_id"], item["unit"]
        totals[key] = totals.get(key, 0.) + item["quantity"]
    return report, totals


def test_assign_legacy_support_to_channel_keeps_other_rows_and_source_metadata(dialogs):
    row = {"id": "legacy", "type": "A", "name": "左岸草皮", "length_m": 12., "side_count": 1,
           "parameters": {"slope_width_m": 3.}, "engineering_note": "现场复核"}
    other = {**deepcopy(row), "id": "other", "route_id": "R", "asset_id": "B"}
    source = {"slope_support_rows": [row, other]}
    dialog = dialogs(source, owner=("R", "A"))
    assert dialog.rows_table.rowCount() == 1 and dialog.rows_table.item(0, 4).text() == "全工程"
    dialog._select_row(0)
    assert dialog.assign_owner.isVisible()
    dialog.assign_owner.click()
    adopt(dialog)
    assert dialog.result() == QDialog.Accepted
    assigned, untouched = dialog.updated_inputs["slope_support_rows"]
    assert (assigned["route_id"], assigned["asset_id"], assigned["length_m"]) == ("R", "A", 12.)
    assert assigned["engineering_note"] == row["engineering_note"] and untouched == other
    assert "asset_id" not in row
    second = dialogs(dialog.updated_inputs, owner=("R", "B"))
    assert [entry["id"] for entry in second.rows] == ["other"]


def test_new_equal_two_side_support_is_saved_by_adopt_without_separate_save(dialogs):
    source = {"networks": [], "project_note": "原工程信息"}
    original = deepcopy(source)
    dialog = dialogs(source)
    dialog.name_edit.setText("两岸草皮")
    dialog.length_edit.setText("10")
    dialog.parameter_edits["slope_width_m"].setText("5")
    dialog.side_choice.button(2).click()
    adopt(dialog)
    assert dialog.result() == QDialog.Accepted
    rows = dialog.updated_inputs["slope_support_rows"]
    assert len(rows) == 1 and rows[0]["length_m"] == 10 and rows[0]["side_count"] == 2
    report, totals = quantities(dialog)
    assert totals["vegetation", "m2"] == 100
    assert totals["drain_concrete", "m3"] == pytest.approx(7.6)
    assert report["scope_complete"]
    assert dialog.updated_inputs["project_note"] == "原工程信息" and source == original


def test_saved_template_reuses_construction_and_anchor_metres_are_per_support_metre(dialogs):
    dialog = dialogs(initial_type="C")
    dialog.parameter_edits["slope_width_m"].setText("4")
    set_rate(dialog, "anchors_3m", "6", unit="m")
    set_rate(dialog, "pvc_drainage", "0.5", unit="m")
    set_rate(dialog, "anchor_grouting", "0.01", unit="m3")
    dialog.template_name.setText("岩坡4米宽")
    click(dialog, "将当前构造保存为模板")
    assert len(dialog.templates) == 1
    template_id = dialog.templates[0]["id"]
    dialog.length_edit.setText("10")
    click(dialog, "保存本条记录")
    first_id = dialog.rows[0]["id"]
    click(dialog, "新增记录")
    dialog.template_choice.setCurrentIndex(dialog.template_choice.findData(template_id))
    assert dialog.parameter_edits["slope_width_m"].text() == "4.0"
    dialog.length_edit.setText("20")
    adopt(dialog)
    assert dialog.result() == QDialog.Accepted and len(dialog.updated_inputs["slope_support_rows"]) == 2
    assert dialog.updated_inputs["slope_support_rows"][0]["id"] == first_id
    report, totals = quantities(dialog)
    assert totals["anchors_3m", "m"] == 180.  # 6m of rods / 1m support × 30m support.
    assert totals["shotcrete", "m3"] == pytest.approx(12.)
    assert report["scope_complete"]
    assert "每米支护" in dialog.rates_table.horizontalHeaderItem(4).text()
    assert "不是每根长度" in dialog.rates_table.horizontalHeaderItem(4).toolTip()


def test_clearing_existing_length_blocks_adoption_and_correction_keeps_identity(dialogs):
    original_row = {"id": "existing", "type": "A", "name": "已录入草皮", "length_m": 10.,
                    "side_count": 1, "parameters": {"slope_width_m": 3.}}
    source = {"networks": [], "slope_support_rows": [original_row]}
    dialog = dialogs(source)
    dialog._select_row(0)
    dialog.length_edit.clear()
    adopt(dialog)
    assert dialog.result() != QDialog.Accepted and dialog.isVisible()
    assert "支护长度" in dialog.error.text()
    assert dialog.rows == [original_row]
    assert dialog.updated_inputs == source
    dialog.length_edit.setText("12")
    adopt(dialog)
    assert dialog.result() == QDialog.Accepted
    assert len(dialog.updated_inputs["slope_support_rows"]) == 1
    assert dialog.updated_inputs["slope_support_rows"][0]["id"] == "existing"
    assert dialog.updated_inputs["slope_support_rows"][0]["length_m"] == 12.
    assert source["slope_support_rows"][0]["length_m"] == 10.


def test_clearing_inherited_dimensions_and_coefficients_stays_missing_after_reopen(dialogs):
    template = {"id": "rock", "type": "C", "name": "原支护模板",
                "parameters": {"slope_width_m": 8.},
                "per_m_items": [{"component_id": "anchors_3m", "quantity_per_m": 6., "unit": "m"}]}
    source = {"networks": [], "slope_support_templates": [template]}
    dialog = dialogs(source, initial_type="C")
    dialog.template_choice.setCurrentIndex(dialog.template_choice.findData("rock"))
    dialog.parameter_edits["slope_width_m"].clear()
    set_rate(dialog, "anchors_3m", "")
    dialog.length_edit.setText("15")
    adopt(dialog)
    assert dialog.result() == QDialog.Accepted
    saved = dialog.updated_inputs["slope_support_rows"][0]
    assert saved["parameters"]["slope_width_m"] is None
    assert saved["per_m_items"][0]["quantity_per_m"] is None
    report, totals = quantities(dialog)
    assert ("shotcrete", "m3") not in totals and ("anchors_3m", "m") not in totals
    assert not report["scope_complete"]
    reopened = dialogs(dialog.updated_inputs, initial_type="C")
    reopened._select_row(0)
    assert reopened.parameter_edits["slope_width_m"].text() == ""
    anchor_index = next(i for i in range(reopened.rates_table.rowCount())
                        if reopened.rates_table.item(i, 5).text() == "anchors_3m")
    assert reopened.rates_table.item(anchor_index, 4).text() == ""
    assert "未计" in reopened.result_text.toPlainText()
    assert source["slope_support_templates"][0] == template


def test_invalid_template_is_not_saved_and_cancel_preserves_caller_data(dialogs):
    source = {"networks": [], "slope_support_rows": [], "slope_support_templates": []}
    dialog = dialogs(source)
    dialog.template_name.setText("测试模板")
    dialog.parameter_edits["slope_width_m"].setText("0")
    click(dialog, "将当前构造保存为模板")
    assert not dialog.templates and "正数" in dialog.error.text()
    dialog.parameter_edits["slope_width_m"].setText("5")
    dialog.length_edit.setText("10")
    click(dialog, "保存本条记录")
    assert len(dialog.rows) == 1
    dialog.rows_table.selectRow(0)
    dialog._select_row(0)
    click(dialog, "新增记录")
    click(dialog, "删除选中记录")
    assert len(dialog.rows) == 1 and "先选择" in dialog.error.text()
    buttons = dialog.findChild(QDialogButtonBox)
    QTest.mouseClick(buttons.button(QDialogButtonBox.Cancel), Qt.LeftButton)
    assert dialog.result() == QDialog.Rejected
    assert dialog.updated_inputs == source
    assert source["slope_support_rows"] == [] and source["slope_support_templates"] == []
