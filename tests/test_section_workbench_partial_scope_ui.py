"""Saved partial TEST scope stays visible without changing calculated records."""
from copy import deepcopy
import json

import pytest

from test_section_workbench_ui import ui, terrain_file, ready
from test_section_workbench_scope_annotations import actual_partial
from app_渠系计算前端.earthwork.workbench_panel import serialize_inputs


PREFIX = "仅所选局部范围；张家山K13+002.790-K17+460.568未计；"


def saved_records(value):
    return json.loads(json.dumps(value))


def assert_partial_view(panel, payload):
    assert panel.summary.text().startswith(PREFIX)
    assert saved_records(panel._result) == saved_records(payload)
    assets = panel._all_assets()
    row = next(index for index, (_, asset) in enumerate(assets) if asset["asset_id"] == "source-0027")
    asset = assets[row][1]
    original = next(asset for network in payload["inputs"]["workbench"]["networks"]
                    for asset in network["assets"] if asset["asset_id"] == "source-0027")
    assert asset["enabled"] is False
    for field in ("section", "construction", "profile_points", "station_start", "station_end"):
        assert asset[field] == original[field]
    assert panel.table.item(row, 0).text() == "张家山"
    assert panel.table.item(row, 2).text() == "K13+002.790 ～ K17+460.568"
    assert panel.table.item(row, 3).text() == "已禁用，未计量"
    assert panel.table.item(row, 3).toolTip() == "已禁用，未计量\nsource-0027"


def test_actual_partial_ready_load_and_project_reopen_keep_scope_and_disabled_status(ui, actual_partial):
    _, payload = actual_partial
    original = deepcopy(payload)
    panel = ui[1]()
    panel.load_result(payload)
    assert panel._valid and panel.file_delivery_button.isEnabled()
    assert panel.file_delivery_button.text() == "保存全部成果"
    assert_partial_view(panel, original)
    saved = json.loads(json.dumps(panel.to_project_dict()))
    reopened = ui[1]()
    reopened.show()
    reopened.results_page_button.click()
    reopened.records_toggle.click()
    assert reopened.messages.isVisible()
    reopened.from_project_dict(saved)
    reopened.results_page_button.click()
    assert reopened.records_toggle.isVisible() and not reopened.records_toggle.isChecked()
    assert not reopened.messages.isVisible()
    reopened.records_toggle.click()
    assert reopened.messages.isVisible()
    assert reopened._valid and reopened.file_delivery_button.isEnabled()
    assert reopened.file_delivery_button.text() == "保存全部成果"
    assert_partial_view(reopened, original)
    assert payload == original


def test_partial_scope_comes_from_saved_result_even_without_scope_in_editable_project_inputs(ui, actual_partial):
    _, payload = actual_partial
    panel = ui[1]()
    panel.load_result(payload)
    saved = json.loads(json.dumps(panel.to_project_dict()))
    for key in ("defined_scope", "partial_acceptance", "acceptance_scope"):
        saved["workbench_inputs"].pop(key, None)
    reopened = ui[1]()
    reopened.from_project_dict(saved)
    assert reopened._valid
    assert "defined_scope" not in reopened._inputs
    assert_partial_view(reopened, payload)


def test_partial_scope_stays_visible_after_stale_and_stale_project_reopen(ui, actual_partial):
    _, payload = actual_partial
    panel = ui[1]()
    panel.load_result(payload)
    original_inputs = serialize_inputs(panel._inputs)
    panel._invalidate()
    assert not panel._valid and not panel.file_delivery_button.isEnabled()
    assert_partial_view(panel, payload)
    assert "输入已改变" in panel.summary.text()
    assert serialize_inputs(panel._inputs) == original_inputs
    reopened = ui[1]()
    reopened.from_project_dict(json.loads(json.dumps(panel.to_project_dict())))
    assert not reopened._valid and not reopened.file_delivery_button.isEnabled()
    assert_partial_view(reopened, payload)
    assert "保存的历史成果" in reopened.summary.text()


def test_opening_new_empty_project_clears_previous_partial_scope(ui, actual_partial):
    _, payload = actual_partial
    panel = ui[1]()
    panel.load_result(payload)
    panel.from_project_dict({"kind": "section_workbench", "schema_version": "1.0", "project_id": "new-project",
                             "workbench_inputs": {"networks": [], "pits": [], "excluded": []}})
    assert panel._result is None and panel.summary.text() == "尚无计算成果"
    assert "仅所选局部范围" not in panel.summary.text() and panel.table.rowCount() == 0


@pytest.mark.parametrize("historical", [False, True])
def test_ordinary_full_test_and_historical_scope_text_are_not_labelled_partial(ui, terrain_file, historical):
    original_panel = ready(ui, terrain_file)
    payload = deepcopy(original_panel._result)
    payload["test_only"] = True
    payload["acceptance_scope"] = "马鹏历史TEST全线；这里的范围说明文字不是局部验收标记。"
    if historical:
        payload.pop("calculation_contract", None)
        payload["inputs"].pop("calculation_contract", None)
    reviewed = ui[1]()
    reviewed.load_result(payload)
    assert "仅所选局部范围" not in reviewed.summary.text()
    assert reviewed.summary.text().startswith("试算草稿；")
    assert reviewed._result == payload
    reopened = ui[1]()
    reopened.from_project_dict(json.loads(json.dumps(reviewed.to_project_dict())))
    assert "仅所选局部范围" not in reopened.summary.text() and saved_records(reopened._result) == saved_records(payload)
