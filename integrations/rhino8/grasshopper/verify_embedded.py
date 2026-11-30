"""真实隐藏 GH 会话与 Qt 主程序共用操作入口的端到端核验。"""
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
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication
from 土石方计算.bridge.server import atomic_json
from 土石方计算.services.workspace import EarthworkWorkspace
from app_渠系计算前端.earthwork.panel import EarthworkPanel


def run(build, output):
    output.mkdir(parents=True, exist_ok=False)
    os.environ["LOCALAPPDATA"] = str(output / "local-appdata")
    control = output / "control"
    control.mkdir()
    source = ROOT / "integrations/rhino8/testcases/rectangular_channel.json"
    snapshot = json.loads(source.read_text(encoding="utf-8"))
    workspace = EarthworkWorkspace(resource_root=output / "resources")
    workspace.set_assets(snapshot["assets"])
    mesh = workspace.resource_root / "terrain.json"
    atomic_json(mesh, snapshot["terrain"])
    workspace.set_terrain({"mesh_path": str(mesh), "mesh_sha256": hashlib.sha256(mesh.read_bytes()).hexdigest(),
                           "source": "TEST 固定地形", "units": "m"})
    workspace.data["settings"].update(snapshot["settings"])
    workspace.data["settings"]["test_only"] = True
    app = QApplication.instance() or QApplication([])
    panel = EarthworkPanel(workspace_factory=lambda: workspace)
    bridge_errors = []
    receiver = workspace.bridge.receiver
    def audited_receive(kind, payload):
        try:
            return receiver(kind, payload)
        except Exception as error:
            bridge_errors.append({"operation": kind, "error": str(error)})
            raise
    workspace.bridge.receiver = audited_receive
    discovery = workspace.start_bridge()
    report = {"passed": False, "desktop_visual_reviewed": False, "checks": [],
              "gha_sha256": hashlib.sha256((build / "QxEarthwork.Grasshopper.gha").read_bytes()).hexdigest()}
    log = (output / "host.log").open("w", encoding="utf-8")
    process = subprocess.Popen([str(build / "QxGrasshopperHost.exe"),
                                r"F:\Program Files\Rhino 8\System", "embedded", str(control), discovery],
                               stdout=log, stderr=subprocess.STDOUT)

    def state():
        try:
            return json.loads((control / "embedded-state.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def until(predicate, label):
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            app.processEvents()
            if process.poll() is not None:
                raise RuntimeError("隐藏会话进程提前退出：" + label)
            if predicate():
                report["checks"].append(label)
                print(label, flush=True)
                return
            if workspace.status()["job_state"] == "FAILED":
                raise RuntimeError(workspace.status()["message"])
            time.sleep(.1)
        raise TimeoutError(label + "：" + panel.message_box.toPlainText() + repr(bridge_errors[-3:]))

    def action(index, name, data=None):
        atomic_json(control / f"action-{index}.json", {"action": name, "data": data or {}})

    try:
        until(lambda: state().get("connected") and state().get("assets"), "隐藏GH连接及建筑物名称列表")
        # 固定测试地形绑定当前真实文档；交互地形选择另由联动案例覆盖。
        terrain = copy.deepcopy(workspace.data["terrain"])
        terrain["document_id"] = workspace.bridge.client["document_id"]
        workspace.set_terrain(terrain)
        assert state()["visible_gh_documents"] == 0
        report["checks"].append("无需打开GH画布或用户操作电池组")
        action(1, "calculate")
        until(lambda: workspace.status()["result_status"] == "READY", "Rhino工作台计算请求经Qt主程序发布")
        until(lambda: state().get("result_status") == "READY" and state().get("objects", 0) > 0, "工作台读取有效量表且模型已入Rhino文档")
        first = copy.deepcopy(workspace.data["last_result"])
        expected = next(case["expected_totals"] for case in json.loads((source.parent / "manifest.json").read_text(encoding="utf-8"))["cases"] if case["snapshot"] == source.name)
        for key, value in expected.items():
            assert abs(first["totals"][key] - value) <= max(.001, abs(value) * .0001), key
        report["checks"].append("首算四项数量与独立参考一致")
        assets = copy.deepcopy(workspace.data["assets"])
        assets[0]["construction"]["working_space_left"] += .2
        assets[0]["construction"]["working_space_right"] += .2
        panel.set_assets(assets)
        until(lambda: state().get("result_status") == "STALE", "主程序改参数后工作台标记旧成果过期")
        action(2, "calculate")
        until(lambda: workspace.status()["result_status"] == "READY" and workspace.data["last_result"]["result_id"] != first["result_id"], "工作台再次发起更新并发布")
        report["first_totals"] = first["totals"]
        report["updated_totals"] = workspace.data["last_result"]["totals"]
        action(3, "show_stage", {"role": "cut"})
        until(lambda: any(event.get("event") == "ui_action" and event.get("action") == "show_stage" for event in workspace.status()["events"]), "工作台显示阶段共用主程序动作入口")
        until(lambda: all(command["acknowledged"] for command in workspace.bridge._commands if command["type"] == "publish"),
              "Rhino已确认最终模型发布命令")
        client = workspace.bridge.client["client_id"]
        saved = workspace.to_dict()
        workspace.restore(saved)
        panel._last_event = 0
        assert workspace.start_bridge() == discovery
        (control / "reconnect").write_text("reconnect", encoding="utf-8")
        until(lambda: workspace.status()["connected"] and workspace.bridge.client["client_id"] != client,
              "同路径重建主程序会话后工作台重新连接")
        until(lambda: state().get("result_status") == "READY" and state().get("connected"), "重连核对原文档及已发布模型身份")
        (control / "close-document").write_text("close", encoding="utf-8")
        until(lambda: state().get("connected") is False and state().get("objects") == 0, "关闭Rhino文档释放隐藏会话")
        report["passed"] = True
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
        report["bridge_errors"] = bridge_errors
        report["passed"] = report["passed"] and process.returncode == 0
        panel.shutdown()
        panel.deleteLater()
        app.processEvents()
        log.close()
        atomic_json(output / "embedded-report.json", report)
    return report["passed"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    raise SystemExit(0 if run(args.build.resolve(), args.output.resolve()) else 1)
