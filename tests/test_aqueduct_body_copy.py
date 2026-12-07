from copy import deepcopy
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog

from app_渠系计算前端.earthwork.aqueduct_body_copy_dialog import CopyAqueductBodyDialog
from 土石方计算.services.aqueduct_body_copy import copy_body_targets, preview_body_copy


def asset(aid, start=0., end=30., *, radius=1.1, straight=.7, flow="1", **extra):
    section = {} if radius is None else {"inner_radius": radius, "inner_height": radius + straight}
    return dict(asset_id=aid, name=aid, section_type="aqueduct_u", station_start=start, station_end=end,
                section=section, flow_section=flow, aqueduct_source_inputs={"Q": 2.5, "n": .014, "slope_inv": 1150.},
                **extra)


def source_asset():
    s = asset("源渡槽", radius=1.2)
    s["section"]["aqueduct_body"] = dict(template_id="SZ1", station_start=0., station_end=30., spans=[15, 15],
        preset_id="project-x", preset_name="12 m 标准跨", preset_reference_span=12.,
        overrides={"Wall": .16, "TieMode": 3, "TiePitch": 1.3},
        hydraulics={"Q": 4.2, "n": .016, "slope_inv": 1800.}, hydraulic_mode="fixed",
        hydraulic_result={"R": 1.2, "f": .8}, hydraulic_user_input_fields=["n"])
    return s


def project(source, *targets):
    return {"networks": [{"network_id": "A", "name": "干渠", "assets": [source, *targets]}]}


def previews(source, *targets, net=False):
    choices = copy_body_targets(project(source, *targets), source, source_route_id="A")
    return [preview_body_copy(source, target, copy_net=net) for target in choices]


def test_target_hydraulic_inputs_and_net_sizes_stay_local_in_both_modes():
    source = source_asset()
    target = asset("目标", radius=1.2, straight=.47)
    target["aqueduct_source_inputs"] = {"Q": 4.2, "n": .014, "slope_inv": 1000.}
    original = deepcopy(target)
    for net in (False, True):
        row, = previews(source, target, net=net)
        config = row.config
        assert config, row.message
        assert row.spans == (12., 12., 6.) and row.span_source == "按参考跨度试排"
        assert config["preset_id"] == "project-x" and config["preset_reference_span"] == 12.
        assert config["overrides"]["Wall"] == .16 and config["overrides"]["TiePitch"] == 1.3
        assert config["overrides"]["Straight"] == pytest.approx(.7 if net else .47)
        assert config["hydraulics"]["n"] == .014 and config["hydraulics"]["slope_inv"] == 1000.
        assert config["hydraulic_result"]["h_design"] > 1.
        assert row.hydraulic_status.startswith("校核通过" if net else "直段偏低")
    assert target == original


def test_target_adopted_spans_precede_frames_and_old_slices_keep_their_origin():
    source = source_asset()
    target = asset("目标#1", 103., 130., parent_asset_id="目标", station_offset=100.)
    other = asset("目标#0", 100., 103., parent_asset_id="目标", station_offset=100.)
    target["section"]["aqueduct_frame_layout"] = {"generated_snapshot": {"columns": [{"station": 13.}, {"station": 21.}]}}
    target["section"]["aqueduct_body"] = dict(template_id="SZ1", spans=[10., 10., 10.],
        overrides={"R": 1.05, "Straight": .65}, hydraulic_mode="fixed",
        hydraulics={"Q": 2.2}, hydraulic_user_input_fields=["Q", "manual_increase_percent"])
    target["aqueduct_source_inputs"]["manual_increase_percent"] = 45.
    first, _ = previews(source, target, other)
    assert first.config, first.message
    assert first.spans == (10., 10., 10.) and first.span_source == "目标已采用"
    assert first.config["station_start"] == 0. and first.config["station_end"] == 30.
    assert first.config["overrides"]["R"] == 1.05 and first.config["hydraulics"]["Q"] == 2.2
    assert "manual_increase_percent" not in first.config["hydraulics"]
    del target["section"]["aqueduct_body"]
    first, _ = previews(source, target, other)
    assert first.config, first.message
    assert first.spans == (10., 8., 9.) and first.span_source == "按目标排架"
    assert first.config["station_start"] == 3.


def test_unresolved_net_requires_target_hydraulics_or_explicit_copy_and_conflicts_block():
    source = source_asset()
    manual = asset("无净空", radius=None)
    manual["aqueduct_source_inputs"].clear()
    auto = asset("从目标流量优选", radius=None)
    conflict = asset("已计手工混凝土")
    conflict["section"]["discrete_components"] = [{"component_id": "tie-old", "scope_category": "tie_rod",
                                                    "material": "混凝土", "unit": "m3"}]
    unresolved, sized, rejected = previews(source, manual, auto, conflict)
    assert unresolved.config is None and "目标净尺寸待定" in unresolved.message
    assert sized.config and sized.config["hydraulic_mode"] == "auto"
    assert sized.config["overrides"]["R"] == sized.config["hydraulic_result"]["R"]
    assert sized.config["overrides"]["R"] != 1.2
    assert rejected.config is None and "手工拉杆混凝土" in rejected.message
    ready, = previews(source, manual, net=True)
    assert ready.config and ready.config["hydraulic_mode"] == "manual"
    assert "Q" not in ready.config["hydraulics"] and ready.config["overrides"]["R"] == 1.2


@pytest.mark.parametrize("mode", [0, 2, 4, 5])
def test_different_span_lengths_keep_tie_rules_and_report_the_warning(mode):
    source = source_asset()
    source["section"]["aqueduct_body"]["overrides"].update(TieMode=mode, TiePositions="0.3, 7, 14")
    target = asset("带尾跨", 0., 20.)
    result, = previews(source, target)
    assert "建议改用控制间距" in result.message
    if mode == 2:
        assert result.config is None and "超出" in result.message
    else:
        assert result.config, result.message
        assert result.config["overrides"]["TieMode"] == mode


def test_rib_conflict_blocks_one_target_and_copying_net_rechecks_the_same_target():
    source = source_asset()
    target = asset("较深槽身", radius=1.2, straight=1.2)
    invalid, = previews(source, target)
    assert invalid.config is None and "端肋" in invalid.message
    good, = previews(source, target, net=True)
    assert good.config, good.message
    assert good.config["overrides"]["Straight"] == .7


def test_copy_dialog_scopes_preflight_and_commit_only_visible_selected_targets():
    app = QApplication.instance() or QApplication([])
    source = source_asset()
    source.update(parent_asset_id="源渡槽总段")
    sibling = asset("源兄弟段", parent_asset_id="源渡槽总段")
    first = asset("同一编号", flow=1.0)
    missing = asset("无水力", radius=None)
    missing["aqueduct_source_inputs"].clear()
    other_flow = asset("其他流量段", flow="2")
    inputs = project(source, sibling, first, missing, other_flow)
    inputs["networks"].append({"route_id": "B", "name": "支渠", "station_prefix": "Z",
                               "assets": [deepcopy(first), {**deepcopy(first), "section_type": "aqueduct_rectangular"}]})
    original = deepcopy(inputs)
    dialog = CopyAqueductBodyDialog(inputs, source, source_route_id="A")
    try:
        dialog.show()
        app.processEvents()
        assert dialog.table.rowCount() == 2 and not dialog.copy_net.isChecked()
        assert not dialog.table.item(1, 0).flags() & Qt.ItemIsUserCheckable
        dialog.select_all_button.click()
        assert len(dialog._checked()) == 1
        dialog.copy_net.click()
        dialog.select_all_button.click()
        assert len(dialog._checked()) == 2
        dialog.copy_net.click()
        assert len(dialog._checked()) == 1
        dialog.scope.setCurrentIndex(1)
        assert dialog.table.rowCount() == 3
        dialog.scope.setCurrentIndex(2)
        assert dialog.table.rowCount() == 4 and "Z0+" in dialog.table.item(3, 1).text()
        dialog.select_all_button.click()
        dialog.apply_button.click()
        assert dialog.result() == QDialog.Accepted
        assert set(dialog.accepted_configs) == {("A", "同一编号"), ("A", "其他流量段"), ("B", "同一编号")}
        assert inputs == original
    finally:
        dialog.close()
