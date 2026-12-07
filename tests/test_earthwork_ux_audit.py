"""挖填构造表单的撤销、放弃和自动勾选。"""
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton

from app_渠系计算前端.earthwork.gate_section_page import GateSectionPage
from app_渠系计算前端.earthwork.pipe_batch_parameters import PipeBatchParametersDialog
from app_渠系计算前端.earthwork.workbench_parameters import AssetParameterDialog
from test_section_workbench_trenchless_scope import pipe
from test_special_pipe_materials_ui import app, source


def test_custom_pipe_materials_survive_delete_and_undo(app):
    dialog = AssetParameterDialog(pipe("管1", 0, 20))
    try:
        dialog.add_pipe_row()
        row = dialog.pipe_table.rowCount() - 1
        for column in (3, 5):
            choice = dialog.pipe_table.cellWidget(row, column)
            choice.addItem("工程专用材料", "legacy_material")
            choice.setCurrentIndex(choice.count() - 1)
        dialog._remove_component_row(dialog.pipe_table, row, dialog.add_pipe_row)
        undo = next(button for button in dialog.findChildren(QPushButton) if button.text() == "撤销")
        undo.click()
        for column in (3, 5):
            choice = dialog.pipe_table.cellWidget(row, column)
            assert choice.currentData() == "legacy_material"
            assert choice.currentText() == "工程专用材料"
    finally:
        dialog.close()


def test_profile_legend_wrap_reserves_axis_label_and_plot_space(app):
    from app_渠系计算前端.earthwork.pipe_preview_chart import PipePreviewChart

    chart = PipePreviewChart()
    chart.resize(335, 220)
    labels = ["明渠设计底高程", "管道设计中心线", "非开挖中心线", "按覆土生成的管轴"]
    series = [([0, 10], [index, index + 1]) for index in range(len(labels))]
    chart.set_data(series, ([0, 10], [6, 8]), series_styles=list(zip(("channel", "pipe", "trenchless", "cover"), labels)))
    plot = chart._layout()[0]
    metrics = chart.fontMetrics()
    positions, rows = chart._legend_positions(plot.right(), metrics)
    assert rows > 1 and len(positions) == len(labels) + 1
    for label, (right, top) in positions.items():
        left = right - metrics.horizontalAdvance(label) - 25
        assert 0 <= left < right <= chart.width()
        assert top + metrics.height() < plot.top()
        if top == 3:
            assert left > metrics.horizontalAdvance("高程（m）") + 8
    chart.close()


def test_support_template_single_choice_becomes_text_and_returns_after_type_change(app):
    from app_渠系计算前端.earthwork.slope_support_dialog import SlopeSupportDialog

    dialog = SlopeSupportDialog({})
    try:
        assert dialog.template_choice.isHidden()
        assert dialog.template_display.label.text() == "不引用模板 / 当前构造"
        kind = dialog.type_choice.currentData()
        dialog.templates.append({"id": "test", "name": "本工程支护", "type": kind})
        dialog._refresh_templates()
        assert not dialog.template_choice.isHidden() and dialog.template_display.label.isHidden()
        dialog.type_choice.setCurrentIndex(1)
        assert dialog.template_choice.isHidden()
        assert dialog.template_display.label.text() == "不引用模板 / 当前构造"
    finally:
        dialog.close()


def test_gate_discard_restores_dimensions_and_calculator_edits(app):
    page = GateSectionPage()
    asset = {"name": "闸 1", "section": {"inner_width": 3, "inner_height": 2},
             "construction": {"gate_length": 8}, "gate_design_flow": 5}
    try:
        page.bind(("route", "gate"), {}, asset, {})
        width = page.edits["section.inner_width"]
        flow = page.calculator.fields["flow"]
        original_width, original_flow = width.text(), flow.text()
        width.selectAll()
        QTest.keyClicks(width, "9")
        flow.selectAll()
        QTest.keyClicks(flow, "8")
        assert page.discard_button.isEnabled()
        page.discard_button.click()
        assert width.text() == original_width
        assert flow.text() == original_flow
        assert not page.discard_button.isEnabled()
    finally:
        page.close()


def test_batch_typing_selects_only_the_edited_field(app):
    inputs = source()
    asset = inputs["networks"][0]["assets"][0]
    dialog = PipeBatchParametersDialog(inputs, selected=("route", asset["asset_id"]))
    try:
        edit = dialog.edits["working_space"]
        assert edit.isEnabled() and not dialog.field_checks["working_space"].isChecked()
        edit.selectAll()
        QTest.keyClicks(edit, "0.76")
        assert dialog.field_checks["working_space"].isChecked()
        assert sum(check.isChecked() for check in dialog.field_checks.values()) == 1
    finally:
        dialog.close()


def test_undo_special_pipe_segment_keeps_the_next_saved_segment(app):
    from app_渠系计算前端.earthwork.pipe_special_segments import PipeSpecialSegmentsWidget
    from test_pipe_special_segments import group, save, segment_records

    initial = save(source(), "ratio", quantity=5)
    current_group = group(initial)
    original, = segment_records(current_group)
    widget = PipeSpecialSegmentsWidget()
    try:
        widget.set_context(initial, current_group["route_id"], current_group["asset_id"])
        widget.table.selectRow(0)
        widget._remove()
        assert not widget._records
        added = save(widget._inputs, "length", quantity=2)
        new_row, = segment_records(group(added))
        widget.set_context(added, current_group["route_id"], current_group["asset_id"])
        undo = next(button for button in widget.findChildren(QPushButton) if button.text() == "撤销")
        undo.click()
        assert {row["key"]: row for row in segment_records(group(widget._inputs))} == {
            new_row["key"]: new_row, original["key"]: original,
        }
    finally:
        widget.close()


def test_aqueduct_empty_legend_diagnostics_and_unit_formatting(app):
    from app_渠系计算前端.earthwork.aqueduct_results import material_subtotals
    from app_渠系计算前端.earthwork.aqueduct_substructure_view import AqueductSubstructureView
    from 土石方计算.io.concise_quantities import UNITS
    from 土石方计算.services.workbench_diagnostics import _body

    view = AqueductSubstructureView()
    try:
        view.set_mode("profile")
        view.site_profile = [(0.0, 100.0, None), (10.0, 100.0, None)]
        view.set_piers([], 0)
        assert view._legend_entries == ()
    finally:
        view.close()
        view.deleteLater()

    assert "Ring" not in _body({}, "invalid", "永久外包占位无效：Ring Self-intersection[1 2]")
    assert "轮廓交点" in _body({}, "invalid", "永久外包占位无效：Ring Self-intersection[1 2]")
    assert UNITS["count"] == "件"

    parts, _ = material_subtotals(
        {"quantity_items": [
            {"asset_id": "a1", "asset_name": "渡槽", "name": "成孔", "material": "drilling", "unit": "m", "quantity": 12.3285},
            {"asset_id": "a1", "asset_name": "渡槽", "name": "支座", "material": "bearing", "unit": "count", "quantity": 32.0},
        ]},
    )
    by_name = {row[2]: (row[5], row[6]) for row in parts}
    assert by_name["成孔"] == ("12.329", "m")
    assert by_name["支座"] == ("32", "件")


def test_component_detail_units_and_chainage_match_saved_route(app, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QDialog, QTabWidget
    from openpyxl import load_workbook
    from app_渠系计算前端.earthwork.workbench_panel import SectionWorkbenchPanel
    from 土石方计算.io.concise_quantities import save_concise_xlsx

    bridge = {"route_id": "r", "asset_id": "a", "asset_name": "渡槽",
              "station_start": 14560., "station_end": 14600.}
    items = [
        dict(bridge, name="止水", quantity=337.5402, unit="m"),
        dict(bridge, name="支座", quantity=32., unit="count"),
        dict(bridge, name="垫层", quantity=0., unit="m3"),
        dict(bridge, route_id="independent_pits", asset_id="p", name="局部切片", quantity=2., unit="m3",
             station_start=-3., station_end=2.5),
    ]
    payload = {"quantity_items": items, "inputs": {"workbench": {"networks": [
        {"network_id": "r", "station_prefix": "渠", "assets": []}
    ]}}}
    panel = SectionWorkbenchPanel()
    try:
        panel._result = payload
        panel._populate_quantity_result(payload)
        assert panel.component_button.text() == "材料构件明细（3 项）"
        def inspect(dialog):
            raw = dialog.findChild(QTabWidget).widget(2)
            assert raw.rowCount() == 3
            assert [raw.item(0, j).text() for j in (3, 4, 8, 9)] == ["渠14+560.000", "渠14+600.000", "337.540", "m"]
            assert [raw.item(1, j).text() for j in (8, 9)] == ["32", "件"]
            assert [raw.item(2, j).text() for j in (3, 4)] == ["-3.000 m", "2.500 m"]
            return QDialog.Accepted
        panel.show_component_quantities()
        window = next(child for child in panel.findChildren(QDialog) if child.isVisible())
        assert not window.isModal()
        inspect(window)
        window.close()
    finally:
        panel.shutdown()
        panel.close()

    path = tmp_path / "工程量.xlsx"
    save_concise_xlsx(payload, path)
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        for name in ("结构形式汇总", "分建筑物工程量"):
            rows = iter(book[name].rows)
            columns = [cell.value for cell in next(rows)]
            quantities = {row[columns.index("单位")].value: row[columns.index("数量")] for row in rows}
            assert (quantities["件"].value, quantities["件"].number_format) == (32, "#,##0")
            assert (quantities["m"].value, quantities["m"].number_format) == (337.5402, "#,##0.000")
    finally:
        book.close()


def test_p1_p2_polish_gate_batch_tunnel_presets_and_results(app):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QComboBox, QDialog
    from app_渠系计算前端.earthwork.aqueduct_scope import AqueductScopePanel
    from app_渠系计算前端.earthwork.aqueduct_substructure_dialog import AqueductSubstructureDialog
    from app_渠系计算前端.earthwork.channel_batch_parameters import ChannelBatchParametersDialog
    from app_渠系计算前端.earthwork.parameter_section_view import ParameterSectionView
    from app_渠系计算前端.earthwork.pipe_special_segments import PipeSpecialSegmentsWidget
    from app_渠系计算前端.earthwork.section_scheme_view import SectionSchemeView
    from app_渠系计算前端.earthwork.workbench_panel import SectionWorkbenchPanel
    from tests.test_aqueduct_foundation_pit_quantities import flat_ground
    from tests.test_aqueduct_frame_generation import alignment as aq_alignment, asset as aq_asset
    from 土石方计算.services.aqueduct_substructure_presets import builtin_presets
    from 土石方计算.services.pipe_batch_parameters import BATCH_FIELDS

    # 1. Presets, colors, and slope unit consistency
    assert all("营顶山渡槽" not in item["source"] for item in builtin_presets().values())
    assert SectionSchemeView.COLORS["bedding"] == "#F3DAA7"
    assert "1:m" in BATCH_FIELDS["excavation_slope_left"][0] and "1 : n" not in BATCH_FIELDS["excavation_slope_left"][0]

    # 2. Gate page: zoom bar, optional concrete_grade badge, same_walls label/redirect, stable badge on draft
    page = GateSectionPage()
    try:
        asset = {
            "asset_id": "g1", "name": "双桥闸", "section": {"inner_width": 3.0, "inner_height": 2.0,
                                                           "base_thickness": 0.4, "wall_thickness_left": 0.3,
                                                           "wall_thickness_right": 0.3},
            "construction": {}, "gate_design_flow": 5,
        }
        ref = {"section_type": "trapezoidal_channel", "flow_section": 1, "section": {"inner_width": 3.0, "inner_height": 2.0}}
        page.bind(("route", "g1"), {"name": "干渠"}, asset, ref)
        page.show()
        app.processEvents()
        assert len(page.zoom_buttons) == 3
        assert page.batch_button.text() == "应用到同类…" and page.exclude_button.text() == "本次不计"
        assert "梯形明渠" in page.reference_label.text()
        assert "可选" in page.field_labels["section.concrete_grade"].text()
        assert "边墙厚度（m）" in page.field_labels["section.wall_thickness_left"].text()
        assert "左边墙" not in page.field_labels["section.wall_thickness_left"].text()
        page.preview.parameterRequested.emit("section.wall_thickness_right")
        assert page.edits["section.wall_thickness_left"].hasFocus()
        # Draft typing must not flip saved source badge from 待补 before applying
        assert "待补" in page.field_labels["construction.gate_length"].text()
        page._edit_changed("construction.gate_length", "12")
        assert "待补" in page.field_labels["construction.gate_length"].text()
    finally:
        page.close()

    # 3. Channel batch dialog: rock_class combo & disable 0-applicable fields
    batch_inputs = {"networks": [{"route_id": "r1", "name": "干渠", "assets": [
        {"asset_id": "c1", "name": "明渠1", "kind": "open_channel", "section_type": "trapezoidal_channel",
         "station_start": 0.0, "station_end": 50.0, "section": {"inner_width": 2.0, "inner_height": 1.5, "side_slope": 1.0},
         "construction": {"excavation_layer_mode": "surface_thickness", "bank_stages_left": [{"height": 1.0, "slope": 1.5}]}},
        {"asset_id": "t1", "name": "隧洞1", "kind": "tunnel", "section_type": "arch_tunnel",
         "station_start": 50.0, "station_end": 120.0, "section": {"inner_width": 2.0, "inner_height": 2.0},
         "construction": {}},
    ]}]}
    batch = ChannelBatchParametersDialog(batch_inputs)
    try:
        assert isinstance(batch.fields["rock_class"][1], QComboBox)
        batch.shape.setCurrentIndex(batch.shape.findData("trapezoidal_channel"))
        assert not batch.fields["excavation_slope"][0].isEnabled()
        assert not batch.fields["bank_slope"][0].isEnabled()
    finally:
        batch.close()

    # 4. Tunnel per-meter takeoff omits bedding
    tview = ParameterSectionView()
    summaries = []
    tview.quantities_changed.connect(summaries.append)
    try:
        tview.set_section_parameters({
            "section_type": "circular_tunnel", "kind": "tunnel",
            "section": {"inner_diameter": 2.0, "lining_thickness": 0.25}, "construction": {},
        })
        assert summaries and "垫层" not in summaries[-1]
    finally:
        tview.close()

    # 5. PipeSpecialSegmentsWidget: disabled mode buttons keep tooltips & clean cancel has no undo toast
    special = PipeSpecialSegmentsWidget()
    try:
        src = source()
        asset_id = src["networks"][0]["assets"][0]["asset_id"]
        special.set_context(src, "route", asset_id)
        assert all(btn.testAttribute(Qt.WA_AlwaysShowToolTips) for btn in special.modes.values())
        special.open_add()
        special.cancel()
        assert not [b for b in special.findChildren(QPushButton) if b.text() == "撤销" and b.isVisible()]
    finally:
        special.close()

    # 6. AqueductSubstructureDialog: Ctrl+Z in untouched input falls through to layout undo
    dlg = AqueductSubstructureDialog(aq_asset(), flat_ground(), alignment=aq_alignment())
    try:
        dlg.show()
        app.processEvents()
        pad_edit = dlg._global_edits["top_interface.bearing_pad_count"][0]
        depth_edit = dlg._global_edits["geology.strong_top_depth_m"][0]
        orig_pad = pad_edit.text()
        pad_edit.setFocus()
        pad_edit.selectAll()
        QTest.keyClicks(pad_edit, "6")
        depth_edit.setFocus()
        app.processEvents()
        assert len(dlg._undo_layouts) >= 1 and not depth_edit.isUndoAvailable()
        dlg._undo_focused_edit(False)
        assert pad_edit.text() == orig_pad
    finally:
        dlg.done(QDialog.Rejected)
        dlg.close()

    # 7. AqueductScopePanel.restore_draft preserves stale state
    scope = AqueductScopePanel()
    try:
        bridge = {"asset_id": "a1", "name": "渡槽", "section_type": "aqueduct_u", "section": {"aqueduct_body": {}}}
        scope.set_asset(bridge, "r1", None, stale=True)
        scope.restore_draft({"route_id": "r1", "parts": [bridge]}, {})
        assert scope._stale is True
    finally:
        scope.close()

    # 8. Mixed aqueduct + tunnel result keeps excavation tiles and applies >=0.0005 threshold to mined chip
    panel = SectionWorkbenchPanel()
    try:
        payload = {
            "excavation_volume": 120.0, "backfill_volume": 30.0, "embankment_volume": 10.0,
            "all_concrete_volume": 50.0, "overburden_volume": 20.0, "bedrock_volume": 10.0,
            "assets": [
                {"asset_id": "aq", "section_type": "aqueduct_u", "kind": "aqueduct", "excavation_volume": 30.0},
                {"asset_id": "tn", "section_type": "circular_tunnel", "kind": "tunnel", "excavation_volume": 90.0},
            ],
            "inputs": {"workbench": {"networks": []}},
        }
        panel._result = payload
        panel._populate_quantity_result(payload)
        assert not panel.result_metric_tiles["total_excavation_volume"].isHidden()
        assert not panel.result_metric_tiles["open_excavation_volume"].isHidden()
        assert not panel.result_metric_tiles["all_concrete_volume"].isHidden()
        assert not panel.result_metric_chips["tunnel_excavation_volume"].isHidden()
        # Tiny floating-point noise < 0.0005 hides tunnel chip
        payload["assets"][1]["excavation_volume"] = 0.0001
        panel._populate_quantity_result(payload)
        assert panel.result_metric_chips["tunnel_excavation_volume"].isHidden()
    finally:
        panel.shutdown()
        panel.close()

