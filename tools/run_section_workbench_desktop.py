"""Run the real main window with observation-only section-workbench evidence."""
from __future__ import annotations
import argparse
from datetime import datetime,timezone
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def main():
    parser=argparse.ArgumentParser();parser.add_argument("--evidence-dir",required=True)
    parser.add_argument("--project",help="Open a saved acceptance project in the real main window")
    parser.add_argument("--verify-editors",action="store_true",help="Exercise and capture the actual board editor, then exit")
    parser.add_argument("--aqueduct-component",choices=("columns","foundation"),default="columns",
        help="Enter the selected child of the aqueduct category")
    args=parser.parse_args()
    evidence=Path(args.evidence_dir).resolve();evidence.mkdir(parents=True,exist_ok=True)
    from app_渠系计算前端.bootstrap import (initialize_runtime_environment,ensure_qfluentwidgets_compat,
        _check_license,build_startup_context,ensure_application)
    initialize_runtime_environment();ensure_qfluentwidgets_compat()
    if not _check_license():return 1
    context=build_startup_context(update_checks_enabled=False)
    app=ensure_application(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    from app_渠系计算前端.app import MainWindow
    window=MainWindow(context, defer_initial_panel=True);window.setWindowTitle("渠系计算 · 土石方工作台验收")
    index=next(i for i,d in enumerate(window._panel_registry.descriptors) if d.key=="earthwork")
    window._switch_to(index);panel=window.earthwork_panel
    events=[]
    bindings={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in [
        ROOT/"app_渠系计算前端/app.py",ROOT/"app_渠系计算前端/earthwork/project_resources.py",
        ROOT/"app_渠系计算前端/earthwork/workbench_panel.py",ROOT/"app_渠系计算前端/earthwork/workbench_parameters.py",
        ROOT/"app_渠系计算前端/earthwork/engineering_drawings_dialog.py",
        ROOT/"app_渠系计算前端/earthwork/aqueduct_substructure_dialog.py",
        ROOT/"app_渠系计算前端/earthwork/section_scheme_view.py",
        ROOT/"土石方计算/services/section_scheme_catalog.py",
        ROOT/"土石方计算/services/section_scheme_bindings.py",
        ROOT/"土石方计算/services/section_terrain_variants.py",
        ROOT/"土石方计算/resources/engineering_drawings/section_schemes.json",
        ROOT/"土石方计算/io/workbench_drawings.py",ROOT/"土石方计算/io/section_exporter.py",
        ROOT/"土石方计算/io/scope_annotations.py",
        ROOT/"土石方计算/io/independent_terrain.py",ROOT/"土石方计算/adapters/workbench_sources.py",
        ROOT/"土石方计算/io/terrain_display.py",
        ROOT/"土石方计算/services/workbench_calculator.py",ROOT/"土石方计算/services/section_geometry.py",
        ROOT/"土石方计算/services/finite_pipe_sections.py",
        ROOT/"土石方计算/services/design_profiles.py",ROOT/"土石方计算/services/unburied_preview.py",
        ROOT/"土石方计算/services/aqueduct_frames.py",
        ROOT/"土石方计算/services/dedicated_structure_geometry.py",
        ROOT/"土石方计算/services/pit_sections.py",
        ROOT/"土石方计算/services/support_validation.py",
        ROOT/"土石方计算/services/workbench_identity.py",
        ROOT/"土石方计算/services/workbench_diagnostics.py",
        ROOT/"土石方计算/services/pipe_axis_continuity.py",
        ROOT/"土石方计算/services/network_section_calculator.py",ROOT/"土石方计算/core/terrain_sections.py"]}
    def record(action,**values):
        events.append({"action":action,"time_utc":datetime.now(timezone.utc).isoformat(),**values})
        (evidence/"desktop_events.json").write_text(json.dumps({"code_bindings":bindings,"events":events},ensure_ascii=False,indent=2),encoding="utf8")
    for name in ("load_input","open_input_async","import_current_project","load_terrain_path","start_calculation","query_station","export_to","to_project_dict","from_project_dict","open_engineering_drawings"):
        original=getattr(panel,name)
        def observed(*a,_name=name,_original=original,**kw):
            record(_name,arguments=[str(v) for v in a] if _name not in ("from_project_dict",) else ["saved_project_data"])
            return _original(*a,**kw)
        setattr(panel,name,observed)
    original_calculated=panel._calculated
    def calculated(value):
        original_calculated(value);payload=value[1]
        record("calculation_applied",valid=panel._valid,section_count=len(payload.get("sections",[])),segment_count=len(payload.get("segments",[])),
               quantities={k:payload.get(k) for k in ("excavation_volume","backfill_volume","embankment_volume","concrete_volume","bedding_volume")})
    panel._calculated=calculated
    if args.project:
        opened=window.project_manager.open_project(str(Path(args.project).resolve()))
        record("project_opened",path=str(Path(args.project).resolve()),opened=opened,valid=panel._valid,
            export_enabled=panel.export_button.isEnabled())
        if not opened:return 3
        window._switch_to(index)
        window.setWindowTitle("渠系计算 · 工程断面看板验收 TEST")
    window.showNormal();window.raise_();window.activateWindow();app.processEvents()
    if args.project:
        window.grab().save(str(evidence/"main_project_reopened.png"))
    record("main_window_ready",process_id=os.getpid(),window_id=int(window.winId()),new_page_type=type(panel).__name__)
    if args.verify_editors:
        from PySide6.QtCore import QThreadPool, QTimer
        from PySide6.QtWidgets import QApplication
        from qfluentwidgets import MessageBox
        from app_渠系计算前端.earthwork.engineering_drawings_dialog import ConstructionSectionWorkspace
        from app_渠系计算前端.earthwork.aqueduct_substructure_dialog import AqueductSubstructureDialog
        from app_渠系计算前端.earthwork.slope_support_dialog import SlopeSupportDialog
        phase={"value":"board","board":None}
        timer=QTimer(window);timer.setInterval(120)
        def finish_probe():
            record("editor_probe_completed",project_modified=bool(getattr(window.project_manager,"_is_dirty",False)),
                valid=panel._valid,export_enabled=panel.export_button.isEnabled(),main_window_enabled=window.isEnabled())
            QTimer.singleShot(100,app.quit)
        def inspect_editor():
            widgets=QApplication.topLevelWidgets()
            if phase["value"]=="board":
                board=next((w for w in panel.findChildren(ConstructionSectionWorkspace) if w.isVisible()),None)
                if board is None:return
                if board._debounce.isActive() or board.runner.isRunning() or board._preview_pending:return
                phase["board"]=board
                component_choice=getattr(board,"aqueduct_component_choice",None)
                if (board._current_part() or {}).get("section_type") in {"aqueduct_u", "aqueduct_rectangular"}:
                    original=json.dumps(board.updated_inputs,ensure_ascii=False,sort_keys=True,default=str)
                    modified=board.has_changes
                    board.grab().save(str(evidence/"board_body_actual.png"))
                    for component in ("columns", "body", "columns"):
                        index = next(i for i in range(board.channel_tabs.count()) if board.channel_tabs.tabData(i) == component)
                        board.channel_tabs.setCurrentIndex(index)
                        app.processEvents()
                    preserved=(original==json.dumps(board.updated_inputs,ensure_ascii=False,sort_keys=True,default=str)
                        and modified==board.has_changes)
                    record("aqueduct_hierarchy_verified",structure_group="渡槽",
                        components=[component_choice.itemText(i) for i in range(component_choice.count())],
                        selected_component=component_choice.currentData(),browse_preserved_inputs=preserved,
                        component_panel_visible=board.substructure_panel.isVisible())
                    if not preserved:raise RuntimeError("Browsing aqueduct components changed engineering inputs")
                phase["value"]="component"
                return
            elif phase["value"]=="component":
                board=phase["board"]
                if board._debounce.isActive() or board.runner.isRunning() or board._preview_pending:return
                record("board_verified",has_loaded_terrain=board._terrain is not None,
                    frame_enabled=board.frame_button.isEnabled() and board.frame_button.isVisible(),dn_enabled=board.dn_button.isEnabled(),
                    record_available=board._record is not None,view_status=board.view_status.text())
                board.grab().save(str(evidence/"board_actual.png"))
                phase["value"]="editor"
                QTimer.singleShot(250,inspect_editor)
                if board.frame_button.isEnabled() and board.frame_button.isVisible():
                    if args.aqueduct_component == "foundation":
                        board._configure_frames_from_scope("foundation")
                    else:
                        board.frame_button.click()
                else:
                    board.support_button.click()
            elif phase["value"]=="editor":
                editor=next((w for w in widgets if isinstance(w,(AqueductSubstructureDialog,SlopeSupportDialog)) and w.isVisible()),None)
                if editor is None:
                    upgrade = next((box for box in window.findChildren(MessageBox) if box.isVisible()
                                    and box.yesButton.text() == "升级并编辑"), None)
                    if upgrade is not None:
                        QTimer.singleShot(250, inspect_editor)
                        upgrade.yesButton.click()
                    return
                app.processEvents();editor.grab().save(str(evidence/"editor_entry_actual.png"))
                if isinstance(editor,AqueductSubstructureDialog):
                    record("frame_entry_verified", initial_component=editor.initial_component, title=editor.windowTitle(),
                           intended_field_visible=editor.table.isVisibleTo(editor))
                    preview = editor.preview()
                    config = preview["section"]["aqueduct_frame_layout"] if preview else {}
                    piers = config.get("generated_snapshot", {}).get("piers", [])
                    record("frame_editor_verified", preview_valid=bool(preview), pier_count=len(piers),
                           message=editor.status_label.text(), initial_component=editor.initial_component,
                           stations=[pier["station"] for pier in piers])
                else:
                    if editor.rows:editor._select_row(min(2,len(editor.rows)-1))
                    record("support_editor_verified",row_count=len(editor.rows),template_count=len(editor.templates))
                app.processEvents();editor.grab().save(str(evidence/"editor_actual.png"))
                phase["value"]="close";editor.reject()
            elif phase["value"]=="close":
                timer.stop()
                # Observe the parent after the modal exec() has unwound and
                # re-enabled it, rather than while reject() is still on stack.
                QTimer.singleShot(100,finish_probe)
        timer.timeout.connect(inspect_editor);timer.start()
        QTimer.singleShot(300,panel.open_engineering_drawings)
        QTimer.singleShot(30000,app.quit)
    result=app.exec()
    if args.verify_editors:
        panel.shutdown()
        QThreadPool.globalInstance().waitForDone()
    if args.verify_editors and not any(item["action"]=="editor_probe_completed" for item in events):
        record("editor_probe_incomplete",phase=phase["value"])
        return 4
    return result


if __name__=="__main__":raise SystemExit(main())
