"""启动可重放的 Rhino 原生联动验收会话，全部资源留在指定目录。"""

from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from 土石方计算.bridge.server import atomic_json
from 土石方计算.services.workspace import EarthworkWorkspace


def run(snapshot_path, terrain_path, output_root, *, duration=1800):
    snapshot = json.loads(Path(snapshot_path).read_text(encoding="utf-8-sig"))
    workspace = EarthworkWorkspace(resource_root=output_root)
    workspace.set_assets(snapshot["assets"])
    workspace.data["settings"].update(snapshot["settings"])
    workspace.data["coordinate_reference"].update(snapshot.get("coordinate_reference", {}))
    discovery = workspace.start_bridge()
    print("Rhino QxConnect 发现文件：" + discovery, flush=True)
    print("验收会话已启动，等待 Rhino；退出后可从结果包恢复。", flush=True)
    atomic_json(Path(output_root) / "acceptance-session.json", {
        "discovery_path": discovery, "snapshot_source": str(Path(snapshot_path).resolve()),
        "terrain_source": str(Path(terrain_path).resolve()), "test_only": True,
    })
    requested = started = saved = False
    previous = None
    deadline = time.monotonic() + duration
    try:
        while time.monotonic() < deadline:
            state = workspace.status()
            summary = (state["connected"], state["job_state"], state["message"])
            if summary != previous:
                print(json.dumps({"connected": summary[0], "job_state": summary[1],
                                  "message": summary[2]}, ensure_ascii=False), flush=True)
                previous = summary
                atomic_json(Path(output_root) / "acceptance-status.json", state)
            if state["connected"] and not requested:
                workspace.request_terrain(terrain_path)
                requested = True
            if workspace.data["terrain"] and not started:
                workspace.create_job()
                started = True
            if state["job_state"] == "READY" and not saved:
                workspace.export_package(Path(output_root) / "原生联动验收.qxearth")
                atomic_json(Path(output_root) / "acceptance-project.json", workspace.to_dict())
                saved = True
                print("模型与工程量已发布，已保存可搬迁验收包。", flush=True)
            command_file = Path(output_root) / "acceptance-command.json"
            if command_file.is_file():
                request = json.loads(command_file.read_text(encoding="utf-8-sig"))
                command_file.unlink()
                command = request.pop("command")
                if command == "stop":
                    break
                if command == "recalculate":
                    workspace.invalidate("construction")
                    workspace.create_job()
                    saved = False
                elif command in {"select", "show_stage", "section", "export_dxf"}:
                    workspace.bridge.enqueue(command, request)
                elif command == "cancel":
                    workspace.cancel_job(state["job_id"])
                else:
                    raise ValueError("未知验收命令")
            time.sleep(0.2)
    finally:
        atomic_json(Path(output_root) / "acceptance-final-status.json", workspace.status())
        workspace.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot")
    parser.add_argument("terrain")
    parser.add_argument("output")
    parser.add_argument("--duration", type=int, default=1800)
    arguments = parser.parse_args()
    run(arguments.snapshot, arguments.terrain, arguments.output, duration=arguments.duration)
