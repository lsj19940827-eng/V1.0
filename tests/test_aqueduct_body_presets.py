import json
import os
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QDialog

from app_渠系计算前端.earthwork.aqueduct_body_dialog import AqueductBodyDialog
from app_渠系计算前端.earthwork.aqueduct_body_preset_dialogs import (
    ManageBodyPresetsDialog, SaveBodyPresetDialog, SUMMARY_ROLE,
)
from tests.test_aqueduct_body_dialog import large_structure, structure
from 土石方计算.services import aqueduct_body_presets as presets
from 土石方计算.services.aqueduct_body import BODY_TEMPLATES
from 土石方计算.services.aqueduct_body_takeoff import preview_body_range


@pytest.fixture
def library(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(presets, "local_presets_path", lambda: tmp_path / "presets.json")
    yield app
    app.processEvents()


def test_project_and_local_presets_are_independent_of_adopted_geometry(library):
    original_builtin = deepcopy(BODY_TEMPLATES)
    incoming = []
    editor = AqueductBodyDialog(large_structure(), project_presets=incoming)
    editor.edits["Wall"].setText(".16")
    editor.edits["R"].setText("1.21")
    record = editor.save_current_preset("标准槽壁", 13., also_local=True)
    assert incoming == [] and not presets.list_local_presets()
    assert editor.preset_catalog("local")[0]["scope"] == "local"
    assert record["scope"] == "project" and record["base_template_id"] == "SZ1"
    assert set(record["parameters"]).isdisjoint({"R", "Straight"})
    assert editor.current_preset()["name"] == "标准槽壁"
    assert not editor.restore_preset_action.isEnabled()
    editor.edits["Wall"].setText(".18")
    editor.edits["Straight"].setText(".72")
    editor.refresh()
    assert editor.restore_preset_action.isEnabled()
    editor.restore_preset_action.trigger()
    assert editor.edits["Wall"].text() == "0.16"
    assert editor.edits["R"].text() == "1.21" and editor.edits["Straight"].text() == ".72"
    assert editor.spans_edit.text() == "15×3 + 8"
    editor.layout_button.click()
    assert editor.spans_edit.text() == "13×4 + 1"
    editor.spans_edit.setText("15×3 + 8")
    editor._apply()
    assert editor.result() == QDialog.Accepted
    config = editor.asset["section"]["aqueduct_body"]
    assert config["template_id"] == "SZ1" and config["preset_id"] == record["preset_id"]
    assert config["preset_name"] == "标准槽壁" and presets.preset_reference_span(config) == 13.
    assert set(config["overrides"]) == set(BODY_TEMPLATES["SZ1"]["parameters"])
    frozen = deepcopy(editor.asset)
    expected = preview_body_range(frozen)

    new_project = AqueductBodyDialog(large_structure())
    assert new_project.use_preset(record["preset_id"], "local")
    assert new_project.edits["Wall"].text() == "0.16" and new_project.edits["R"].text() == "1.2"
    new_project.edit_preset("local", record["preset_id"], new_name="本机标准")
    assert editor.project_presets[0]["name"] == "标准槽壁"
    assert presets.list_local_presets()[0]["name"] == "标准槽壁"
    new_project._apply()
    assert presets.list_local_presets()[0]["name"] == "本机标准"
    new_project.edit_preset("local", record["preset_id"])
    assert presets.list_local_presets()
    new_project._apply()
    assert not presets.list_local_presets()
    orphan = AqueductBodyDialog(frozen)
    assert orphan.current_preset()["preset_id"] == record["preset_id"]
    assert orphan._result == expected and editor.asset == frozen
    assert BODY_TEMPLATES == original_builtin


def test_sparse_project_preset_saves_geometry_and_optional_net_dimensions(library):
    record = {
        "preset_id": "my_u", "name": "小跨槽身", "scope": "project", "base_template_id": "SZ3",
        "reference_span": 10., "reference_tie_pitch": 1.2, "include_net_dimensions": True,
        "parameters": {"Wall": .13, "R": .72, "Straight": .61},
    }
    source = [deepcopy(record)]
    editor = AqueductBodyDialog(structure(), project_presets=source)
    assert editor.use_preset("my_u", "project")
    assert editor.edits["R"].text() == "0.72" and editor.edits["Straight"].text() == "0.61"
    assert editor.edits["TiePitch"].text() == "1.2" and editor.hydraulic_mode == "fixed"
    assert not editor.restore_preset_action.isEnabled()
    editor.edits["R"].setText(".73")
    editor.refresh()
    assert not editor.restore_preset_action.isEnabled()
    editor.edit_preset("project", "my_u", new_name="施工图 A")
    assert source == [record]
    editor._apply()
    assert editor.result() == QDialog.Accepted
    config = editor.asset["section"]["aqueduct_body"]
    assert config["preset_name"] == "施工图 A" and config["overrides"]["R"] == .73
    assert config["overrides"]["Wall"] == .13 and config["overrides"]["TieMode"] == 3


def test_preset_controls_show_specs_save_manage_and_reject_duplicates(library, monkeypatch):
    editor = AqueductBodyDialog(structure())
    combo = editor.template_choice
    assert all(combo.findText(title) >= 0 for title in ("内置标准预设","本工程预设（完整替换）","本机预设（完整替换）"))
    for code in (entry["preset_id"] for entry in editor.preset_catalog("builtin")):
        subtitle = combo.itemData(combo.findData(code), SUMMARY_ROLE)
        assert all(part in subtitle for part in ("R ", "槽壁/槽底", "顶梁", "端肋", "拉杆间距", BODY_TEMPLATES[code]["name"]))
    visited = []
    def save(dialog):
        visited.append(dialog.span_edit.text())
        assert "12 m 跨" in dialog.name_edit.text() and "槽壁" in dialog.name_edit.text() and "槽底" in dialog.name_edit.text()
        assert not dialog.net_check.isChecked() and not dialog.scope_choice.currentData()
        assert "应用到当前渡槽" in dialog.scope_note.text()
        dialog.scope_choice.setCurrentIndex(1)
        assert "同时保存本工程与本机预设" in dialog.scope_note.text()
        dialog.scope_choice.setCurrentIndex(0)
        dialog.name_edit.setText("工程试用")
        dialog._save()
        return dialog.result()
    monkeypatch.setattr(SaveBodyPresetDialog, "exec", save)
    editor.preset_menu_button.menu().actions()[0].trigger()
    assert visited == ["12"] and editor.current_preset()["name"] == "工程试用"
    manager = ManageBodyPresetsDialog(editor)
    assert manager.rename_button.isEnabled() and "参考跨度 12 m" in manager.detail.toPlainText()
    manager._edit(editor.current_preset(), "现场规格")
    assert editor.current_preset()["name"] == "现场规格"
    manager.tree.setCurrentItem(manager.tree.topLevelItem(0).child(0))
    assert not manager.rename_button.isEnabled() and not manager.delete_button.isEnabled()
    with pytest.raises(ValueError, match="同名"):
        editor.save_current_preset("现场规格", 12.)
    saved = editor.current_preset()
    manager._edit(saved, None)
    assert editor.project_presets == []
    assert not manager.rename_button.isEnabled()
    editor.reject()
    assert not presets.local_presets_path().exists()


def test_local_catalog_failure_does_not_replace_file_or_project_draft(library):
    original = b"{broken"
    presets.local_presets_path().write_bytes(original)
    editor = AqueductBodyDialog(structure())
    assert editor.apply_button.isEnabled() and "本机槽身预设库" in editor.notice.text()
    with pytest.raises(ValueError):
        editor.save_current_preset("本机方案", 12., also_local=True)
    assert editor.project_presets == [] and presets.local_presets_path().read_bytes() == original
    editor.save_current_preset("本工程方案", 12.)
    assert len(editor.project_presets) == 1


def test_concurrent_local_names_keep_sparse_records_and_extra_metadata(library):
    records = [dict(preset_id=k, name=k, base_template_id="SZ3", scope="local", reference_span=12.,
                    reference_tie_pitch=1.14, parameters={"Wall": .13}, future={"owner": k})
               for k in ("A", "B")]
    path = presets.local_presets_path()
    path.write_text(json.dumps(records), encoding="utf-8")
    with ThreadPoolExecutor(max_workers=2) as executor:
        updated = [executor.submit(presets.edit_local_preset, k, new_name=k+"改") for k in ("A", "B")]
        for job in updated:
            job.result()
    assert json.loads(path.read_text(encoding="utf-8")) == [dict(r, name=r["name"]+"改") for r in records]
