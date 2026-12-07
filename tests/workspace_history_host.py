"""Mount a section editor with project history in isolated widget fixtures."""
from copy import deepcopy

from app_渠系计算前端.earthwork.engineering_drawings_dialog import ConstructionSectionWorkspace
from app_渠系计算前端.earthwork.workbench_panel import SectionWorkbenchPanel


def workspace_with_history(*args, **kwargs):
    editor = ConstructionSectionWorkspace(*args, **kwargs)
    host = SectionWorkbenchPanel()
    editor.destroyed.connect(host.deleteLater)
    host.hide()
    editor.project_host = host
    editor.initial_changes = editor.has_changes
    host._inputs = editor.updated_inputs

    def accept_inputs(inputs):
        before = host.edit_history.snapshot()
        host._inputs = editor.updated_inputs
        host.edit_history.record("应用断面修改", before)

    editor.inputs_applied.connect(accept_inputs)
    return editor


def undo_project(editor):
    panel = editor.project_host
    assert panel.edit_history.restore()
    current = editor._asset()
    key = (current["route_id"], current["asset_id"]) if current else None
    editor.updated_inputs = deepcopy(panel._inputs)
    editor.has_changes = editor.initial_changes or bool(panel.edit_history.undo)
    editor._refresh_assets(key)
