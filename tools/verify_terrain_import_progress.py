"""Capture real small-DXF import feedback, with a measured GUI heartbeat.

Run with the project virtual environment; no source drawing is required::

    .venv\\Scripts\\python.exe tools\\verify_terrain_import_progress.py

The default fixture is imported through the production background API. Its
cache save is briefly held by an Event, so the screenshot records an actual
pending cache stage. Pass --source for a real drawing: that path has no
intentional hold and captures the real TIN-building stage when available.
"""
from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import os
from pathlib import Path
import statistics
import sys
import threading
import time


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path,
                        default=ROOT / "outputs" / "terrain_import_perf_20261021")
    parser.add_argument("--source", type=Path,
                        help="Existing source terrain; import without the synthetic cache hold.")
    parser.add_argument("--compare-baseline", type=Path,
                        help="Saved terrain_import_benchmark.json for exact mesh/source/report comparison.")
    parser.add_argument("--hold-seconds", type=float, default=2.,
                        help="Synthetic fixture only: cache-stage screenshot hold (1 to 5 seconds).")
    parser.add_argument("--timeout", type=float, default=30., help="Maximum import wait in seconds.")
    parser.add_argument("--max-heartbeat-gap", type=float, default=1.,
                        help="Maximum accepted GUI heartbeat gap in seconds during the held stage.")
    parser.add_argument("--visible", action="store_true", help="Show the temporary verification window.")
    arguments = parser.parse_args()
    if arguments.source is not None and not arguments.source.is_file():
        parser.error("--source must name an existing terrain file")
    if arguments.compare_baseline is not None and (arguments.source is None or not arguments.compare_baseline.is_file()):
        parser.error("--compare-baseline requires --source and an existing baseline JSON")
    if not 1. <= arguments.hold_seconds <= 5.:
        parser.error("--hold-seconds must be between 1 and 5")
    if arguments.timeout <= arguments.hold_seconds or arguments.max_heartbeat_gap < .1:
        parser.error("--timeout must exceed the hold; --max-heartbeat-gap must be at least 0.1")
    return arguments


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def create_survey(path):
    import ezdxf

    document = ezdxf.new("R2013")
    document.units = 6
    for x in range(0, 61, 10):
        for y in range(0, 61, 10):
            document.modelspace().add_point((x, y, 100. + .2 * x), dxfattribs={"layer": "GCD"})
    document.modelspace().add_polyline3d([(25., y, 105.) for y in (0., 30., 60.)],
                                       dxfattribs={"layer": "SQX"})
    document.modelspace().add_text("原始资料中的非地形文字", dxfattribs={"insert": (0., 0.)})
    document.saveas(path)


def heartbeat_summary(timestamps, start, end):
    anchors = [start, *[value for value in timestamps if start < value < end], end]
    gaps = [right - left for left, right in zip(anchors, anchors[1:])]
    return {"timer_interval_ms": 100, "heartbeat_count": len(anchors) - 2,
            "observed_seconds": round(end - start, 4),
            "max_gap_seconds": round(max(gaps, default=0.), 4),
            "median_gap_seconds": round(statistics.median(gaps), 4) if gaps else 0.}


def main():
    args = parse_args()
    if not args.visible:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QFont, QFontDatabase
    from PySide6.QtWidgets import QApplication, QMessageBox
    from app_渠系计算前端.earthwork.workbench_panel import SectionWorkbenchPanel
    from 土石方计算.io import independent_terrain as terrain
    from 土石方计算.io import terrain_preprocessor, terrain_clean_export, terrain_quality
    from 土石方计算.io.dxf_terrain_reader import DXFTerrainReader
    from 土石方计算.core.tin_builder import TINBuilder

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    synthetic = args.source is None
    source = args.source.resolve() if args.source is not None else output / "progress_fixture.dxf"
    if synthetic:
        create_survey(source)
    original_sha = sha256(source)
    screenshot = output / "progress_ui.png"
    audit_path = output / "progress_ui.json"
    original_local_app_data = os.environ.get("LOCALAPPDATA")
    os.environ["LOCALAPPDATA"] = str(output / "ui_verification_cache")
    app = QApplication.instance() or QApplication([])
    font = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "msyh.ttc"
    if font.is_file():
        QFontDatabase.addApplicationFont(str(font))
        app.setFont(QFont("Microsoft YaHei", 9))
    panel = None
    timer = QTimer()
    timer.setInterval(100)
    ticks, stages, warnings = [], [], []
    timer.timeout.connect(lambda: ticks.append(time.perf_counter()))
    old_warning = QMessageBox.warning
    QMessageBox.warning = lambda *arguments: warnings.append(str(arguments[-1]))
    entered, release = threading.Event(), threading.Event()
    audit = {"status": "FAIL", "scenario": ("实际小型 DXF 后台导入，缓存前暂挂截图" if synthetic
                                              else "实际原图后台导入，无人为暂停"),
             "source_path": str(source), "source_sha256": original_sha,
             "synthetic_fixture": synthetic,
             "fixture_measured_point_count": 49 if synthetic else None,
             "fixture_contour_count": 1 if synthetic else None,
             "coverage_limit": ("心跳覆盖本次小图导入，不能替代大图各阶段响应验证。" if synthetic
                                else "实测本次原图后台导入的界面响应；导入前读取原图 SHA256。")}
    production_sources = {}
    for owner in (terrain, TINBuilder, SectionWorkbenchPanel, DXFTerrainReader,
                  terrain_quality, terrain_clean_export, terrain_preprocessor):
        module = owner if inspect.ismodule(owner) else inspect.getmodule(owner)
        path = Path(module.__file__).resolve()
        production_sources[path.name] = {"path": str(path), "sha256_before": sha256(path)}
    audit["production_sources"] = production_sources
    audit["source"] = {"path": str(source), "sha256_before": original_sha, "bytes": source.stat().st_size}
    started = None
    exit_code = 1
    capture_pending = [None]

    def capture_feedback(trigger_stage):
        bar_position = panel.progress.mapTo(panel, panel.progress.rect().topLeft())
        audit["during_import"] = {
            "trigger_stage": trigger_stage,
            "feedback_visible": panel.feedback.isVisible(),
            "feedback_in_page_root": panel.feedback.parentWidget() is panel,
            "feedback_outside_process_records": not panel.result_details.isAncestorOf(panel.feedback),
            "process_records_visible": panel.result_details.isVisible(),
            "progress_bar_visible": panel.progress.isVisible(),
            "progress_bar_y": bar_position.y(),
            "indeterminate_progress": panel.progress.minimum() == panel.progress.maximum() == 0,
            "state_text": panel.feedback.state_label.text(),
            "stage_text": panel.feedback.message_label.text(),
            "elapsed_text": panel.feedback.elapsed_label.text(),
            "cancel_visible": panel.cancel_button.isVisible(),
            "cancel_enabled": panel.cancel_button.isEnabled(),
            "background_running": panel.runner.isRunning(),
            "tin_ready": panel._tin is not None,
        }
        assert panel.grab().save(str(screenshot)), "无法保存进度截图"
        audit["screenshot"] = {"path": str(screenshot), "sha256": sha256(screenshot),
                               "width": panel.width(), "height": panel.height()}

    def record_stage(generation, stage, fraction, message):
        stages.append({"generation": generation, "stage": stage, "fraction": fraction,
                       "message": message, "elapsed_seconds": round(time.perf_counter() - started, 4)})
        if not synthetic and stage in ("terrain_build", "terrain_cache") and capture_pending[0] is None:
            capture_pending[0] = stage

    def pump_until(predicate):
        deadline = time.monotonic() + args.timeout
        while time.monotonic() < deadline:
            app.processEvents()
            if capture_pending[0] is not None and "during_import" not in audit and panel.runner.isRunning():
                capture_feedback(capture_pending[0])
            if predicate():
                app.processEvents()
                return
            time.sleep(.005)
        raise TimeoutError("地形导入界面核验等待超时")

    try:
        panel = SectionWorkbenchPanel()
        panel.setWindowTitle("土石方算量 — 实际地形导入进度核验")
        panel.resize(1440, 1000)
        panel.output_directory.setText(str(output / "ui_verification_delivery"))
        # Match the production benchmark's explicit defaults exactly; avoid
        # comparing an omitted default with the same value explicitly supplied.
        panel._terrain_options = {"conflict_policy": "points_priority", "duplicate_point_policy": "max",
                                  "contour_crossing_policy": "release_conflicting_segments"}
        audit["terrain_options"] = {**panel._terrain_options,
            "clean_output_dir": str(output / "ui_verification_delivery" / "地形自动净化" / source.stem)}
        audit["terrain_mode"] = panel.terrain_mode.currentData()
        audit["profile_enabled"] = False
        panel.show()
        app.processEvents()
        actual_cache = panel._cache_tin

        def held_cache(tin, token, options):
            entered.set()
            while not release.wait(.05):
                token.raise_if_cancelled()
            token.raise_if_cancelled()
            return actual_cache(tin, token, options)

        if synthetic:
            panel._cache_tin = held_cache
        panel._task_progress_event.connect(record_stage)
        timer.start()
        started = time.perf_counter()
        panel.load_terrain_path(source)
        if synthetic:
            pump_until(lambda: entered.is_set() and "保存计算地形缓存" in panel.feedback.message_label.text())
            hold_start = time.perf_counter()
            pump_until(lambda: time.perf_counter() - hold_start >= args.hold_seconds)
            hold_end = time.perf_counter()
            app.processEvents()
            capture_feedback("terrain_cache")
            audit["held_stage_heartbeat"] = heartbeat_summary(ticks, hold_start, hold_end)
            audit["intentional_cache_hold_seconds"] = round(hold_end - hold_start, 4)
            release.set()
        else:
            audit["intentional_cache_hold_seconds"] = 0.
        pump_until(lambda: not panel.runner.isRunning())
        ended = time.perf_counter()
        audit["whole_import_heartbeat"] = heartbeat_summary(ticks, started, ended)
        audit["ui_ready_elapsed_seconds"] = round(ended - started, 4)
        audit["usable_seconds"] = audit["ui_ready_elapsed_seconds"]
        audit["ui_ready_definition"] = "后台导入、缓存保存与成功回调均完成，主区域进度条显示完成。"
        identity = panel._terrain_identity
        audit["import_report"] = identity
        cache = Path(identity.get("cache_path", ""))
        audit["artifacts"] = {"cache": {"path": str(cache), "sha256": identity.get("cache_sha256")}}
        audit["after_import"] = {
            "tin_ready": panel._tin is not None,
            "feedback_active": panel.feedback.active,
            "state_text": panel.feedback.state_label.text(),
            "progress_value": panel.progress.value(),
            "cache_path": str(cache),
            "cache_sha256": identity.get("cache_sha256"),
            "cache_exists": cache.is_file(),
            "cache_checksum_matches": cache.is_file() and sha256(cache) == identity.get("cache_sha256"),
            "source_unchanged": sha256(source) == original_sha,
            "terrain_display_running": panel.terrain_display_runner.isRunning(),
            "messages": panel.messages.toPlainText(),
        }
        audit["source"]["sha256_after"] = sha256(source)
        audit["source"]["unchanged"] = original_sha == audit["source"]["sha256_after"]
        if args.compare_baseline:
            from tools.benchmark_terrain_import import _compare_baseline
            audit["before_after_equivalence"] = _compare_baseline(
                args.compare_baseline, audit, panel._tin, terrain.load_terrain)
            assert audit["before_after_equivalence"]["all_equal"], "基线网格、测量来源或质量处理结果不一致"
        assert "during_import" in audit, "原图导入在抓图前结束；未产生运行阶段截图，不能验收进度可见性"
        before, after = audit["during_import"], audit["after_import"]
        required_flags = ("feedback_visible", "feedback_in_page_root", "feedback_outside_process_records",
                          "progress_bar_visible", "indeterminate_progress", "cancel_visible", "cancel_enabled",
                          "background_running")
        assert all(before[key] for key in required_flags), before
        assert not before["tin_ready"] and not before["process_records_visible"], before
        if synthetic:
            assert "保存计算地形缓存" in before["stage_text"], before
            pulse = audit["held_stage_heartbeat"]
            assert pulse["heartbeat_count"] >= 5, pulse
            assert pulse["max_gap_seconds"] <= args.max_heartbeat_gap, pulse
        else:
            audit["whole_import_heartbeat"]["max_gap_threshold_seconds"] = args.max_heartbeat_gap
            audit["whole_import_heartbeat"]["threshold_passed"] = (
                audit["whole_import_heartbeat"]["max_gap_seconds"] <= args.max_heartbeat_gap)
        assert after["tin_ready"] and not after["feedback_active"], after
        assert after["progress_value"] == 100 and after["cache_checksum_matches"], after
        assert after["source_unchanged"] and not warnings, warnings
        audit["status"] = "PASS"
        exit_code = 0
    except Exception as error:
        audit["error"] = f"{type(error).__name__}: {error}"
    finally:
        release.set()
        timer.stop()
        if panel is not None:
            panel.shutdown()
            audit["worker_stopped"] = panel.runner.wait(5000)
            audit["display_worker_stopped"] = panel.terrain_display_runner.wait(5000)
            panel.close()
            panel.deleteLater()
            app.processEvents()
        QMessageBox.warning = old_warning
        if original_local_app_data is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = original_local_app_data
        audit["stages"] = stages
        audit["warnings"] = warnings
        for value in production_sources.values():
            value["sha256_after"] = sha256(value["path"])
            value["unchanged_during_run"] = value["sha256_before"] == value["sha256_after"]
        if not all(value["unchanged_during_run"] for value in production_sources.values()):
            audit["status"] = "FAIL"
            audit["production_source_changed_during_run"] = True
            exit_code = 1
        audit_path.write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"status": audit["status"], "audit_path": str(audit_path),
                          "screenshot_path": str(screenshot), "error": audit.get("error")},
                         ensure_ascii=False), flush=True)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
