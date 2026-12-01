"""The overview, pipe editors and quantity engine adopt the same construction."""

from copy import deepcopy

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

from app_渠系计算前端.earthwork.pipe_batch_parameters import PipeBatchParametersDialog
from test_pipe_batch_special_validation import _special_c
from test_pipe_construction_objects import _three_pressure_runs
from test_pipe_construction_workflow import open_pipe_specials
from test_pipe_replacement_workflow import dn700
from test_section_workbench_trenchless_scope import FIXED, network, pipe, terrain
from test_section_workbench_ui import inputs as channel_inputs, ui
from test_special_pipe_materials import group, quantity, selected
from 土石方计算.services.default_section_schemes import ensure_default_section_schemes
from 土石方计算.services.pipe_batch_parameters import apply_pipe_batch_parameters
from 土石方计算.services.pipe_general_section import effective_pipe_sections
from 土石方计算.services.pipe_special_segments import save_pipe_segment
from 土石方计算.services.workbench_calculator import calculate_workbench


def _open_overview(ui, inputs):
    app, create, _, _ = ui
    panel = create()
    panel._inputs = inputs
    panel._refresh_assets()
    panel.show()
    assert panel._show_preparation_overview()
    panel.preparation_tabs.setCurrentWidget(panel.pipe_overview)
    app.processEvents()
    return panel, panel.pipe_overview


def _batch_dialog(overview, monkeypatch, rows, values):
    for row in range(overview.table.rowCount()):
        state = Qt.Checked if row in rows else Qt.Unchecked
        overview.table.item(row, 0).setCheckState(state)
    opened = []

    def edit(dialog):
        prefills = {name: field.text() for name, field in dialog.edits.items()}
        opened.append((dialog, prefills))
        for field, value in values.items():
            dialog.field_checks[field].setChecked(True)
            dialog.edits[field].setText(str(value))
        if values:
            dialog.accept()
        else:
            dialog.reject()
        return dialog.result()

    monkeypatch.setattr(PipeBatchParametersDialog, "exec", edit)
    overview.batch.click()
    (dialog, prefills), = opened
    if values:
        assert dialog.updated_inputs is not None, dialog.message.text()
    return dialog, prefills


def _quantities(inputs):
    return calculate_workbench(terrain(), inputs, accuracy=FIXED)[1]["rows"]


def test_overview_displays_drawing_fixed_length_slopes_on_layered_ordinary_pipe(ui):
    value = dn700()
    value["networks"][0]["assets"][0]["construction"].update(excavation_layer_mode="surface_thickness",
        overburden_thickness=1., overburden_slope_left=.6, overburden_slope_right=.7,
        bedrock_slope_left=.3, bedrock_slope_right=.4)
    spec = group(value)
    value = save_pipe_segment(value, spec["group_id"], mode="length", quantity=10., scheme=selected("tzk_pipe_paddy"),
                              overrides={"construction.foundation_replacement.side_slope": .5})
    _, overview = _open_overview(ui, value)
    text = overview.table.item(0, 9).text()
    assert "分层放坡" in text and "（长度特殊段 左 0，右 0）" in text


def _check_numeric_fields(edits, expected):
    for field, value in expected.items():
        assert float(edits[field].text()) == pytest.approx(value), field


def test_fresh_dn700_defaults_and_explicit_batch_edits_match_all_three_views_and_volumes(ui, monkeypatch):
    inputs = _three_pressure_runs()
    for route in inputs["networks"]:
        part = route["assets"][0]
        part["design_profile"] = {"reference": "pipe_axis", "elements": [{
            "kind": "line", "station_start": part["station_start"], "station_end": part["station_end"],
            "z_start": 8., "slope": 0.,
        }]}
        part["construction"].update(burial_mode="actual_axis", target_mode="restore_terrain",
                                    excavation_slope_left=0., excavation_slope_right=0.,
                                    topsoil_stripping_thickness_m=0.)
    panel, overview = _open_overview(ui, inputs)
    table = overview.table
    defaults = {"bedding_thickness": .15, "bedding_angle": 120., "working_space": .8,
                "manual_backfill_height": .5}
    edits = {"bedding_thickness": .22, "bedding_angle": 150., "working_space": .9,
             "manual_backfill_height": .75}

    def check_table(row, expected):
        assert float(table.item(row, 8).text()) == expected["bedding_thickness"]
        assert float(table.item(row, 10).text()) == expected["bedding_angle"]
        assert list(map(float, table.item(row, 11).text().split("/"))) == [expected["working_space"]] * 2
        assert float(table.item(row, 12).text()) == expected["manual_backfill_height"]

    def check_general(row, expected):
        table.cellDoubleClicked.emit(row, 1)
        assert panel.section_views.currentWidget() is panel.pipe_page
        _check_numeric_fields(panel.pipe_general.edits, {
            "construction.pipe_seat.base_thickness": expected["bedding_thickness"],
            "construction.pipe_seat.support_angle": expected["bedding_angle"],
            "construction.working_space_left": expected["working_space"],
            "construction.working_space_right": expected["working_space"],
            "construction.backfill_partition.above_crown_height_m": expected["manual_backfill_height"],
        })
        assert panel._show_preparation_overview()

    assert table.rowCount() == 3
    for row in range(3):
        check_table(row, defaults)
    check_general(1, defaults)
    before = _quantities(panel._inputs)
    _, prefills = _batch_dialog(overview, monkeypatch, (0, 2), edits)
    assert {field: float(prefills[field]) for field in defaults} == defaults
    for row, expected in enumerate((edits, defaults, edits)):
        check_table(row, expected)
        check_general(row, expected)
    _, reopened = _batch_dialog(overview, monkeypatch, (0, 2), {})
    assert {field: float(reopened[field]) for field in edits} == edits

    after = _quantities(panel._inputs)
    # Horizontal DN700 at z=8 under z=10 ground. Vertical trenches are
    # 2.30 m wide by 2.50 m deep before, and 2.50 m by 2.57 m after.
    for field, initial, changed in (("excavation_volume", 57.5, 64.25),
                                    ("bedding_volume", 6.72470, 10.69062),
                                    ("mechanical_backfill_volume", 26.45, 22.5),
                                    ("manual_backfill_volume", 20.48303, 27.21711)):
        assert [r[field] for r in before] == pytest.approx([initial] * 3, abs=1e-4)
        assert [r[field] for r in after] == pytest.approx([changed, initial, changed], abs=1e-4)


def test_layered_slopes_are_shown_and_only_applicable_fields_can_change_quantities(ui, monkeypatch):
    layered = pipe("layered", 0., 20.)
    layered["construction"].update(excavation_layer_mode="surface_thickness", overburden_thickness=.6,
                                   overburden_slope_left=1.5, overburden_slope_right=1.25,
                                   bedrock_slope_left=.5, bedrock_slope_right=.75)
    plain = pipe("single", 20., 40.)
    panel, overview = _open_overview(ui, {"networks": [network([layered, plain], 40.)]})

    slope_text = overview.table.item(0, 9).text()
    for value in ("分层", "覆盖层", "基岩", "1.5", "1.25", "0.5", "0.75"):
        assert value in slope_text
    overview.table.cellDoubleClicked.emit(0, 1)
    general = panel.pipe_general
    assert all(path not in general.edits or not general.edits[path].isEnabled()
               for path in ("construction.excavation_slope_left", "construction.excavation_slope_right"))
    captions = " ".join(label.text() for label in general.findChildren(QLabel) if label.isVisible())
    assert "覆盖层" in captions and "基岩" in captions
    assert panel._show_preparation_overview()
    with pytest.raises(ValueError, match="分层|覆盖层|基岩"):
        apply_pipe_batch_parameters(panel._inputs, [("route", "layered")], {"excavation_slope_left": 2.75})

    before = _quantities(panel._inputs)
    dialog, _ = _batch_dialog(overview, monkeypatch, (0,), {"working_space": .9})
    assert all(not dialog.field_checks[field].isEnabled()
               for field in ("excavation_slope_left", "excavation_slope_right"))
    assert "覆盖层 1.5，基岩 0.5" in dialog.scope_notes["excavation_slope_left"].text()
    assert "覆盖层 1.25，基岩 0.75" in dialog.scope_notes["excavation_slope_right"].text()
    assert overview.table.item(0, 9).text() == slope_text
    after = _quantities(panel._inputs)
    assert [r["excavation_volume"] for r in before] == pytest.approx([215.325, 118.8])
    assert [r["excavation_volume"] for r in after] == pytest.approx([258.525, 118.8])


def test_mixed_project_shows_layered_slopes_and_explicit_length_slopes_matching_old_values(ui):
    value = dn700()
    part = value["networks"][0]["assets"][0]
    part["construction"].update(excavation_layer_mode="surface_thickness", overburden_thickness=.6,
                                overburden_slope_left=1.5, overburden_slope_right=1.25,
                                bedrock_slope_left=.4, bedrock_slope_right=.75)
    spec = group(value)
    key = spec["route_id"], spec["asset_id"]
    paths = ("construction.excavation_slope_left", "construction.excavation_slope_right")
    value = save_pipe_segment(value, spec["group_id"], mode="length", quantity=10., scheme=selected("tzk_pipe_c"),
                              overrides={**dict.fromkeys(paths, .5), "construction.foundation_replacement.side_slope": .4})
    value["networks"].extend(channel_inputs()["networks"])
    panel, overview = _open_overview(ui, value)

    expected = "分层放坡　覆盖层 1.5 / 1.25，基岩 0.4 / 0.75"
    assert overview.table.item(0, 9).text() == expected + "（长度特殊段 左 0.5，右 0.5）"
    panel.preparation_tabs.setCurrentWidget(panel.parameter_overview)
    tree = panel.parameter_overview
    rows = [tree.topLevelItem(index) for index in range(tree.topLevelItemCount())]
    pipe_row, = [item for item in rows if item.data(0, Qt.UserRole) == key]
    assert pipe_row.text(4) == expected


@pytest.mark.parametrize(("mode", "initial_volume", "changed_volume"), [
    ("support_chord", 3.48213, 5.86992),
    ("support_chord_plus_sides", 4.98525, 7.46992),
])
def test_fixed_height_chord_width_uses_batch_angle_in_general_section_and_quantity(
        ui, monkeypatch, mode, initial_volume, changed_volume):
    part = pipe("chord", 0., 20.)
    part["construction"].update(bedding_thickness=0., pipe_seat={
        "enabled": True, "material_role": "bedding", "material": "sand", "base_thickness": .15,
        "bottom_width_mode": mode, "height": .25, "extension": .1, "support_angle": 90.,
    })
    plain = pipe("other", 20., 40.)
    panel, overview = _open_overview(ui, {"networks": [network([part, plain], 40.)]})
    before = _quantities(panel._inputs)
    dialog, prefills = _batch_dialog(overview, monkeypatch, (0,), {"bedding_angle": 150.})
    assert dialog.field_checks["bedding_angle"].isEnabled()
    assert float(prefills["bedding_angle"]) == 90.
    assert float(overview.table.item(0, 10).text()) == 150.
    overview.table.cellDoubleClicked.emit(0, 1)
    angle = panel.pipe_general.edits["construction.pipe_seat.support_angle"]
    assert angle.isEnabled() and float(angle.text()) == 150.
    assert panel._inputs["networks"][0]["assets"][0]["construction"]["pipe_seat"]["height"] == .25

    after = _quantities(panel._inputs)
    assert before[0]["bedding_volume"] == pytest.approx(initial_volume, abs=1e-4)
    assert after[0]["bedding_volume"] == pytest.approx(changed_volume, abs=1e-4)
    assert before[1]["bedding_volume"] == pytest.approx(after[1]["bedding_volume"])


def test_length_segment_slope_differences_and_batch_result_match_special_section_and_material_volume(ui, monkeypatch):
    paths = ("construction.excavation_slope_left", "construction.excavation_slope_right")
    value, key = _special_c("length", dict.fromkeys(paths, .6))
    value["networks"].append({**network([pipe("other", 0., 20.)]), "route_id": "other"})
    panel, overview = _open_overview(ui, value)
    table = overview.table
    row = next(i for i in range(table.rowCount()) if tuple(table.item(i, 1).data(Qt.UserRole)) == key)

    def check_special(slope, volume):
        widget = open_pipe_specials(ui[0], panel, key)
        if widget.pages.currentIndex() == 0:
            widget.table.selectRow(0)
            widget.edit_button.click()
        _check_numeric_fields(widget._inline_editor.fields, dict.fromkeys(paths, slope))
        payload = calculate_workbench(terrain(), panel._inputs, accuracy=FIXED)[1]
        assert quantity(payload, "foundation_replacement") == pytest.approx(volume, abs=1e-6)
        assert panel._show_preparation_overview()

    text = table.item(row, 9).text()
    assert all(label in text for label in ("0.5 / 0.5", "长度特殊段", "左 0.6", "右 0.6"))
    check_special(.6, 12.877307)
    fields = ("excavation_slope_left", "excavation_slope_right")
    dialog, prefills = _batch_dialog(overview, monkeypatch, (row,), dict.fromkeys(fields, .8))
    assert all(prefills[field] == "" and dialog.edits[field].placeholderText() == "各段当前值不同" for field in fields)
    assert table.item(row, 9).text() == "0.8 / 0.8"
    _, prefills = _batch_dialog(overview, monkeypatch, (row,), {})
    assert all(float(prefills[field]) == .8 for field in fields)
    check_special(.8, 12.157307)


def test_stationed_special_batch_keeps_original_until_both_slopes_are_compatible(ui, monkeypatch):
    value, key = _special_c("station")
    other = pipe("other", 0., 20.)
    other["construction"].update(bedding_thickness=0., encasement={
        "enabled": True, "side_thickness": .2, "bottom_thickness": .2, "top_thickness": .2,
    })
    value["networks"].append({**network([other]), "route_id": "other", "network_id": "other"})
    panel, overview = _open_overview(ui, value)
    table = overview.table
    row = next(i for i in range(table.rowCount()) if tuple(table.item(i, 1).data(Qt.UserRole)) == key)
    before = panel._inputs

    def excavation():
        return sum(result["excavation_volume"] for result in _quantities(panel._inputs)
                   if result["route_id"] == key[0])

    def edit(dialog):
        left, right = "excavation_slope_left", "excavation_slope_right"
        _check_numeric_fields(dialog.edits, {left: .5, right: .5})
        dialog.field_checks[left].setChecked(True)
        dialog.edits[left].setText("0.8")
        dialog.accept()
        assert dialog.updated_inputs is None and panel._inputs is before
        assert "K0+005～K0+015" in dialog.message.text() and "石渣换填收坡" in dialog.message.text()
        assert table.item(row, 9).text() == "0.5 / 0.5"
        assert excavation() == pytest.approx(445.308360)
        dialog.field_checks[right].setChecked(True)
        dialog.edits[right].setText("0.8")
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(PipeBatchParametersDialog, "exec", edit)
    table.item(row, 0).setCheckState(Qt.Checked)
    overview.batch.click()
    assert table.item(row, 9).text() == "0.8 / 0.8"
    assert excavation() == pytest.approx(535.765860)


@pytest.mark.parametrize("section", [
    {"inner_diameter": .7, "wall_thickness": .02, "material": "steel"},
    {"nominal_diameter_m": .7, "earthwork_envelope_only": True},
])
def test_unbound_angle_only_edit_keeps_resolved_bedding_depth_and_trench_floor(section):
    part = pipe("p", 0., 20.)
    part["section"] = section
    del part["construction"]["bedding_thickness"]
    inputs = {"networks": [network([part], 20.)]}
    before, = _quantities(inputs)
    result = apply_pipe_batch_parameters(inputs, [("route", "p")], {"bedding_angle": 150.})

    changed = result["networks"][0]["assets"][0]
    assert changed["section"] == section
    assert effective_pipe_sections([changed])[0]["construction"]["pipe_seat"]["base_thickness"] == .15
    bound, report = ensure_default_section_schemes(result)
    assert not report["errors"]
    seat = bound["networks"][0]["assets"][0]["construction"]["pipe_seat"]
    assert (seat["support_angle"], seat["base_thickness"]) == (150., .15)

    after, = _quantities(result)
    assert after["excavation_volume"] == pytest.approx(before["excavation_volume"])
    assert after["bedding_volume"] > before["bedding_volume"]
    if "wall_thickness" in section:
        assert after["excavation_volume"] == pytest.approx(87.696)
        assert after["bedding_volume"] == pytest.approx(11.869634, abs=1e-6)


@pytest.mark.parametrize("depth", [None, 0., .23])
def test_out_of_table_angle_edit_preserves_pending_or_entered_depth(depth):
    part = pipe("p", 0., 20.)
    part["section"].update(outer_diameter=3.5, inner_diameter=3.3)
    if depth is None:
        del part["construction"]["bedding_thickness"]
    else:
        part["construction"]["bedding_thickness"] = depth
    inputs = {"networks": [network([part], 20.)]}
    result = apply_pipe_batch_parameters(inputs, [("route", "p")], {"bedding_angle": 150.})
    changed = result["networks"][0]["assets"][0]
    draft = effective_pipe_sections([changed])[0]["construction"]["pipe_seat"]
    assert draft["support_angle"] == 150. and draft.get("base_thickness") == depth
    bound, report = ensure_default_section_schemes(result)
    if depth is None:
        assert changed["construction"].get("bedding_thickness") is None
        assert not report["changed"] and any("base_thickness" in err for err in report["errors"])
    else:
        assert not report["errors"]
        assert bound["networks"][0]["assets"][0]["construction"]["pipe_seat"]["base_thickness"] == depth


@pytest.mark.parametrize("use_default", [True, False])
def test_legacy_angle_with_empty_support_angle_matches_across_views_and_quantities(ui, monkeypatch, use_default):
    part = pipe("legacy", 0., 20.)
    part["construction"].update(bedding_thickness=0., pipe_seat={
        "material_role": "bedding", "support_angle": None, "angle": 90.,
        "base_thickness": .15, "bottom_width_mode": "trench_bottom",
    })
    if not use_default:
        part["construction"]["foundation_replacement"] = {"enabled": False}
    inputs = {"networks": [network([part, pipe("other", 20., 40.)], 40.)]}
    panel, overview = _open_overview(ui, inputs)
    assert overview.table.item(0, 10).text() == "90"
    _, prefills = _batch_dialog(overview, monkeypatch, (0,), {})
    assert float(prefills["bedding_angle"]) == 90.
    overview.table.cellDoubleClicked.emit(0, 1)
    assert float(panel.pipe_general.edits["construction.pipe_seat.support_angle"].text()) == 90.

    reference = deepcopy(inputs)
    reference["networks"][0]["assets"][0]["construction"]["pipe_seat"]["support_angle"] = 90.
    assert _quantities(inputs)[0]["bedding_volume"] == pytest.approx(_quantities(reference)[0]["bedding_volume"])
    assert part["construction"]["pipe_seat"]["support_angle"] is None
