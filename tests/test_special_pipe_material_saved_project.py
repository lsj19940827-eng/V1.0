"""The actual main-page project codec retains adopted material mode and soil data."""
from copy import deepcopy
import pytest

from atomic_json import atomic_write_json
from app_渠系计算前端.project_codec import ProjectCodec
from app_渠系计算前端.earthwork.project_resources import prepare_project_resources
from app_渠系计算前端.earthwork.workbench_panel import restore_inputs, serialize_inputs
from test_section_workbench_ui import ui
from test_special_pipe_material_workbench import ground, source, length_source, FIXED, SOIL, plain
from 土石方计算.services.workbench_calculator import calculate_workbench


def test_reopening_a_retired_siphon_binding_keeps_its_quantities_and_working_space(ui, tmp_path, monkeypatch):
    from test_pipe_special_segments import siphon_source
    from test_section_scheme_bindings import scheme
    from 土石方计算.services import section_scheme_bindings as bindings
    from 土石方计算.services.section_scheme_catalog import load_section_schemes

    _, create, _, _ = ui
    drawing = scheme("tangniwan_3", drawing_id="pipe", structure_group="倒虹管", section_types=["circular_siphon"],
                     source_preview="previews/tangniwan_3.svg")
    with monkeypatch.context() as old_version:
        old_version.setattr(bindings, "is_selectable_section_scheme", lambda *_: True)
        inputs = bindings.apply_section_scheme(siphon_source(), route_id="route", asset_id="pipe",
            station_start=0., station_end=50., scheme=drawing, overrides={"construction.working_space_left": 1.25})
    result, payload = calculate_workbench(ground(), inputs, accuracy=FIXED)
    panel = create()
    panel.step.setValue(10.)
    panel._inputs = restore_inputs(payload["inputs"]["workbench"])
    panel._tin = ground()
    panel._calculated((result, deepcopy(payload)))
    path = tmp_path / "已保存的倒虹管断面.qxproj"
    atomic_write_json(path, prepare_project_resources({"version": "2.0", "earthwork_panel": panel.to_project_dict()}, path))
    reopened = create()
    reopened.from_project_dict(ProjectCodec.read(str(path))["earthwork_panel"])
    assert reopened._valid and reopened.file_delivery_button.isEnabled()
    assert reopened.file_delivery_button.text() == "保存全部成果"
    assert reopened._result["quantity_items"] == payload["quantity_items"]
    assert reopened._result["input_hash"] == payload["input_hash"]
    part, = reopened._inputs["networks"][0]["assets"]
    assert part["section_scheme_id"] == drawing["scheme_id"]
    assert part["construction"]["working_space_left"] == 1.25
    assert [s["scheme_id"] for s in bindings.scheme_candidates(part, load_section_schemes())] == [
        "tzk_siphon_" + letter for letter in "abcde"]


def test_c_project_reopens_with_manual_width_and_drawing_linked_slope(ui, tmp_path, monkeypatch):
    from test_pipe_replacement_workflow import dn700
    from test_special_pipe_materials import base, group, quantity, selected
    from 土石方计算.services.pipe_special_segments import save_pipe_segment, segment_records
    from 土石方计算.services.replacement_geometry import WIDTH, SLOPE

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "cache"))
    _, create, _, _ = ui
    panel = create()
    data = dn700()
    manual_width = 3.0123456789
    panel._inputs = save_pipe_segment(data, group(data)["group_id"], scheme=selected("tzk_pipe_c"),
            mode="station", start=5., end=15., overrides={WIDTH: manual_width})
    file = tmp_path / "C型换填.qxproj"
    state = {"version": "2.0", "earthwork_panel": panel.to_project_dict()}
    atomic_write_json(file, prepare_project_resources(state, file))
    reopened = create()
    reopened.from_project_dict(ProjectCodec.read(str(file))["earthwork_panel"])
    record, = segment_records(group(reopened._inputs))
    assert record["overrides"][WIDTH] == manual_width
    assert SLOPE not in record["overrides"]
    assert quantity(base(reopened._inputs), "foundation_replacement") == pytest.approx(10. * .6 * (manual_width - .5 * .6))


def test_actual_project_codec_reopens_current_length_results_without_recalculation(ui, tmp_path):
    _app, create, _, warnings = ui
    value = length_source(source())
    result, payload = calculate_workbench(ground(), value, accuracy=FIXED)
    panel = create()
    panel.step.setValue(10.)
    panel._inputs = restore_inputs(payload["inputs"]["workbench"])
    panel._tin = ground()
    panel._calculated((result, deepcopy(payload)))
    assert panel._valid, panel.messages.toPlainText()
    state = panel.to_project_dict()
    path = tmp_path / "特殊材料按长度_保存重开.qxproj"
    atomic_write_json(path, prepare_project_resources({"version": "2.0", "earthwork_panel": state}, path))
    reopened_state = ProjectCodec.read(str(path))["earthwork_panel"]
    reopened = create()
    reopened.from_project_dict(reopened_state)
    assert reopened._valid and reopened.file_delivery_button.isEnabled(), reopened.messages.toPlainText()
    assert reopened.file_delivery_button.text() == "保存全部成果"
    assert reopened._result["input_hash"] == payload["input_hash"]
    assert reopened._result["quantity_items"] == payload["quantity_items"]
    assert plain(reopened._result["sections"]) == plain(payload["sections"])
    assert {key: reopened._result[key] for key in SOIL} == {key: payload[key] for key in SOIL}
    assert serialize_inputs(reopened._inputs)["special_pipe_materials"] == value["special_pipe_materials"]
    reopened.show()
    reopened.results_page_button.click()
    assert reopened.result_metrics.isVisible()
    assert "土方保留原断面依据" in reopened.result_metrics.text()
    assert f"{payload['all_concrete_volume']:,.3f} m³" in reopened.result_metric_chips["all_concrete_volume"].text()
    assert not warnings
