"""用真实 Grasshopper 电池和主程序服务验证发送、计算、失效、更新与工程包。"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from 土石方计算.bridge.server import atomic_json
from 土石方计算.services.workspace import EarthworkWorkspace
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication
from app_渠系计算前端.earthwork.panel import EarthworkPanel


def run(build, output):
    output = output.resolve()
    if output.exists() and any(output.iterdir()):
        raise ValueError("请使用新的空核验目录")
    output.mkdir(parents=True, exist_ok=True)
    os.environ["LOCALAPPDATA"] = str(output / "local-appdata")
    source = ROOT / "integrations/rhino8/testcases/rectangular_channel.json"
    snapshot = json.loads(source.read_text(encoding="utf-8"))
    control = output / "control"
    control.mkdir()
    atomic_json(control / "terrain.json", snapshot["terrain"])
    atomic_json(control / "axis.json", {"asset_id": snapshot["assets"][0]["asset_id"],
                                        "points": [[0, 0, 99.2], [20, 0, 99.2]]})
    workspace = EarthworkWorkspace(resource_root=output / "resources")
    workspace.set_assets(snapshot["assets"])
    workspace.data["settings"].update(snapshot["settings"])
    workspace.data["settings"]["test_only"] = True
    workspace.data["coordinate_reference"].update(snapshot["coordinate_reference"])
    app = QApplication.instance() or QApplication([])
    panel = EarthworkPanel(workspace_factory=lambda: workspace)
    discovery = workspace.start_bridge()
    report = {"passed": False, "test_only": True, "desktop_visual_reviewed": False,
              "checks": [], "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
              "gha_sha256": hashlib.sha256((build / "QxEarthwork.Grasshopper.gha").read_bytes()).hexdigest()}
    log = (output / "host.log").open("w", encoding="utf-8")
    process = subprocess.Popen([str(build / "QxGrasshopperHost.exe"),
                                r"F:\Program Files\Rhino 8\System", "bridge", str(control), discovery],
                               stdout=log, stderr=subprocess.STDOUT)

    def state():
        path = control / "gh-state.json"
        try:
            return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        except (FileNotFoundError, PermissionError):
            # 原生线程原子替换时的短暂共享冲突留待下一轮读取。
            return {}

    def until(predicate, label, timeout=60):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            app.processEvents()
            if process.poll() is not None:
                raise RuntimeError(f"Grasshopper 进程退出 {process.returncode}：{label}")
            if predicate():
                report["checks"].append(label)
                print(label, flush=True)
                return
            status = workspace.status()
            if status["job_state"] == "FAILED":
                raise RuntimeError(status["message"])
            time.sleep(0.1)
        raise TimeoutError(label + " 超时；" + repr(state()))

    try:
        until(lambda: bool(workspace.data["terrain"]), "GH连接与地形发送")
        until(lambda: workspace.data["assets"][0]["alignment"].get("source") == "rhino_curve", "GH完整原生轴线发送与绑定")
        workspace.create_job()
        until(lambda: workspace.status()["result_status"] == "READY", "后台计算与两阶段发布")
        until(lambda: bool(state().get("result_path")) and not state().get("result_errors")
              and state().get("cut_preview_count", 0) > 0, "GH真实成果电池解算与几何预览输出")
        first = copy.deepcopy(workspace.data["last_result"])
        manifest = json.loads((source.parent / "manifest.json").read_text(encoding="utf-8"))
        expected = next(case["expected_totals"] for case in manifest["cases"] if case["snapshot"] == source.name)
        for key, value in expected.items():
            assert abs(first["totals"][key] - value) <= max(0.001, abs(value) * 0.0001), key
        report["checks"].append("首算四项工程量与既有独立参考一致")
        assets = copy.deepcopy(workspace.data["assets"])
        assets[0]["construction"]["working_space_left"] += 0.2
        assets[0]["construction"]["working_space_right"] += 0.2
        panel.set_assets(assets)
        until(lambda: not any(state().get("result_path", []))
              and all(not row or row == [""] for row in state().get("quantities", [])), "修改参数后GH清空当前成果输出")
        workspace.create_job()
        until(lambda: workspace.status()["result_status"] == "READY"
              and workspace.data["last_result"]["result_id"] != first["result_id"], "修改后重新计算并发布")
        until(lambda: bool(state().get("result_path")) and not state().get("result_errors")
              and state().get("cut_preview_count", 0) > 0, "GH更新成果预览")
        second = copy.deepcopy(workspace.data["last_result"])
        assert second["totals"]["cut_volume"] > first["totals"]["cut_volume"]
        package = output / "Grasshopper联动测试.qxearth"
        workspace.export_package(package)
        restored = EarthworkWorkspace(resource_root=output / "restored")
        try:
            restored.import_package(package)
            assert restored.data["last_result"]["totals"] == second["totals"]
        finally:
            restored.close()
        report["checks"].append("成果工程包导出与恢复")
        report.update(passed=True, first_totals=first["totals"], updated_totals=second["totals"],
                      preview_state=state(), package=str(package))
        (control / "close-document").write_text("close", encoding="utf-8")
        until(lambda: bool(state()) and not any(state().get("result_path", []))
              and state().get("cut_preview_count") == 0, "关闭Rhino文档后清除当前成果和预览")
    except Exception as error:
        report["error"] = str(error)
        raise
    finally:
        (control / "stop").write_text("stop", encoding="utf-8")
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        report["host_exit_code"] = process.returncode
        report["passed"] = report["passed"] and process.returncode == 0
        panel.shutdown()
        panel.deleteLater()
        app.processEvents()
        log.close()
        atomic_json(output / "bridge-report.json", report)
    return report["passed"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    raise SystemExit(0 if run(args.build.resolve(), args.output) else 1)
