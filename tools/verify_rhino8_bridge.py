"""在真实 Rhino 内核核验发布、取消、恢复、搬迁及导出；不代替桌面视觉验收。"""
from __future__ import annotations

import argparse
import copy
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app_渠系计算前端.earthwork.exporters import COLUMNS, export_quantity_table
from 土石方计算.bridge.server import atomic_json, file_hash
from 土石方计算.services.workspace import EarthworkWorkspace, VOLUME_KEYS


def require(condition, message):
    """验收断言不能被 Python 优化开关关闭。"""
    if not condition:
        raise AssertionError(message)


def close_number(actual, expected, description, *, absolute=1e-7, relative=1e-9):
    require(isinstance(actual, (int, float)) and not isinstance(actual, bool)
            and math.isfinite(actual), description + " 不是有限数值")
    require(math.isclose(actual, expected, abs_tol=absolute, rel_tol=relative),
            f"{description} 不一致：实际 {actual!r}，预期 {expected!r}")


def resource_references(data):
    """按资源合同独立枚举引用，不调用被测打包器的资源收集函数。"""
    references = []
    result = data.get("last_result") or {}
    for source in (data, result.get("calculation_input") or {}):
        terrain = source.get("terrain") or {}
        if terrain.get("mesh_path"):
            references.append((terrain, "mesh_path", "mesh_sha256"))
        for asset in source.get("assets", []):
            alignment = asset.get("alignment") or {}
            for field in ("native_curve_path", "native_axis_path"):
                if alignment.get(field):
                    references.append((alignment, field, field.removesuffix("_path") + "_sha256"))
            for curve in alignment.get("native_pipe_curves", []):
                if curve.get("path"):
                    references.append((curve, "path", "sha256"))
    if result.get("model_path"):
        references.append((result, "model_path", "model_sha256"))
    return references


def check_excel(result, target):
    """重新读取实际 XLSX，核对全部数量、复核值、汇总及 TEST 标签。"""
    from openpyxl import load_workbook

    export_quantity_table(result, target, result_status="READY", test_only=False)
    book = load_workbook(target, read_only=True, data_only=False)
    try:
        actual = list(book["挖填工程量"].iter_rows(values_only=True))
        require(actual[0] == ("成果状态", "参数来源", *[label for _, label in COLUMNS]), "Excel 字段标题错误")
        require(len(actual) == len(result["rows"]) + 2, "Excel 明细行数不符")
        require(result.get("test_only") is True, "合成验收成果必须冻结 TEST 标签")
        purpose = "测试参数验收，不能作为工程设计成果"
        for index, source in enumerate(result["rows"], 1):
            require(actual[index][:2] == ("当前已发布结果", purpose), "Excel 状态或 TEST 标签丢失")
            for offset, (field, _) in enumerate(COLUMNS, 2):
                value, cell = source.get(field), actual[index][offset]
                if isinstance(value, (float, int)) and not isinstance(value, bool):
                    close_number(cell, value, f"Excel 第 {index} 行 {field}")
                elif isinstance(value, (list, tuple)):
                    require((cell or "") == "；".join(str(item) for item in value), f"Excel {field} 文本不符")
                else:
                    require(cell == value or (cell is None and value == ""), f"Excel {field} 不符")
        columns = {field: index + 2 for index, (field, _) in enumerate(COLUMNS)}
        require(actual[-1][columns["name"]] == "全线汇总", "Excel 缺少汇总行")
        for field in VOLUME_KEYS:
            close_number(actual[-1][columns[field]], result["totals"][field], "Excel 汇总 " + field)
        info = dict(book["成果依据与状态"].iter_rows(values_only=True))
        for label, expected in (("结果标识", result["result_id"]), ("输入指纹", result["input_hash"]),
                                ("模型文件", result["model_path"]), ("参数来源", purpose)):
            require(info.get(label) == expected, "Excel 依据页不符：" + label)
    finally:
        book.close()
    return {"path": str(target), "sha256": file_hash(target), "rows": len(result["rows"]),
            "totals": copy.deepcopy(result["totals"]), "test_only": True}


def mesh_volume(faces, label):
    """独立按定向闭合面片求交换网格体积，并拒绝仅轮廓或开口面。"""
    import numpy as np

    vertices, indices, indexed_faces = [], {}, []
    for face in faces:
        row = []
        for point in face:
            coordinates = tuple(float(value) for value in point)
            require(all(math.isfinite(value) for value in coordinates), label + " 含无效顶点")
            key = tuple(round(value, 9) for value in coordinates)
            if key not in indices:
                indices[key] = len(vertices)
                vertices.append(coordinates)
            index = indices[key]
            if not row or row[-1] != index:
                row.append(index)
        if len(row) > 1 and row[0] == row[-1]:
            row.pop()
        if len(row) >= 3:
            indexed_faces.append(row)
    require(indexed_faces, label + " 缺少实际三维面片，不能用线框代替实体")
    edges = {}
    for face in indexed_faces:
        for a, b in zip(face, face[1:] + face[:1]):
            key = (min(a, b), max(a, b))
            count, balance = edges.get(key, (0, 0))
            edges[key] = (count + 1, balance + (1 if a < b else -1))
    require(all(count >= 2 and count % 2 == 0 and balance == 0 for count, balance in edges.values()),
            label + " 交换网格未形成定向闭合实体")
    points = np.asarray(vertices, dtype=float)
    points -= points.mean(axis=0)
    terms = []
    for face in indexed_faces:
        first = points[face[0]]
        for index in range(1, len(face) - 1):
            terms.append(float(np.dot(first, np.cross(points[face[index]], points[face[index + 1]]))) / 6)
    return abs(math.fsum(terms)), len(indexed_faces)


def check_dxf(target, result):
    """独立回读按角色输出的真实闭合网格，以交换近似精度复核冻结量表。"""
    import ezdxf
    from ezdxf.render import MeshBuilder

    require(target.is_file() and target.stat().st_size > 0, "Rhino 未生成非空 DXF")
    drawing = ezdxf.readfile(target)
    audit = drawing.audit()
    require(not audit.errors, "原生 DXF 存在结构错误：" + str(audit.errors))
    model = list(drawing.modelspace())
    require(bool(model), "DXF 模型空间为空")
    require(drawing.header.get("$INSUNITS") == 6, "DXF 未保持米单位")
    types, by_layer = {}, {}
    for entity in model:
        kind = entity.dxftype()
        types[kind] = types.get(kind, 0) + 1
        faces = []
        if kind == "POLYLINE" and (entity.is_poly_face_mesh or entity.is_polygon_mesh):
            mesh = MeshBuilder.from_polyface(entity)
            faces = [[mesh.vertices[index] for index in face] for face in mesh.faces]
        elif kind == "MESH":
            faces = [[entity.vertices[index] for index in face] for face in entity.faces]
        elif kind == "3DFACE":
            faces = [list(entity.wcs_vertices())]
        if faces:
            by_layer.setdefault(entity.dxf.layer.upper(), []).extend(faces)
    role_volumes, differences, face_counts = {}, {}, {}
    for role in ("cut", "backfill", "embankment"):
        expected = result["totals"][role + "_volume"]
        layer = "QX_EW_" + role.upper()
        if expected > 0 or by_layer.get(layer):
            actual, count = mesh_volume(by_layer.get(layer, []), layer)
        else:
            actual, count = 0.0, 0
        close_number(actual, expected, "DXF " + role + " 实体体积", absolute=0.001, relative=0.005)
        role_volumes[role], differences[role], face_counts[role] = actual, actual - expected, count
    structure_volume, count = mesh_volume(by_layer.get("QX_EW_STRUCTURE", []), "QX_EW_STRUCTURE")
    require(structure_volume > 0, "DXF 未保留结构实体")
    role_volumes["structure"], face_counts["structure"] = structure_volume, count
    require(by_layer.get("QX_EW_TERRAIN"), "DXF 未保留真实地形面")
    return {"path": str(target), "sha256": file_hash(target), "bytes": target.stat().st_size,
            "model_entities": len(model), "entity_types": types, "units": "m",
            "dxf_audit_errors": len(audit.errors), "dxf_audit_fixes": len(audit.fixes),
            "role_mesh_volumes": role_volumes, "volume_differences": differences,
            "role_face_counts": face_counts, "solid_export_verified": True,
            "absolute_volume_tolerance": 0.001, "relative_volume_tolerance": 0.005,
            "quantity_authority": "正式数量取原始3DM和已发布量表；DXF网格交换体积独立复核"}


def check_package(workspace, package, destination):
    """实际解包至另一目录，核对字节，并确认篡改包不能改变当前工程。"""
    original = workspace.to_dict()
    original_hash = workspace._input_hash()
    source_paths = {str(Path(owner[field]).resolve()) for owner, field, _ in resource_references(original)}
    workspace.export_package(package)
    with zipfile.ZipFile(package) as archive:
        names = archive.namelist()
        require(len(names) == len(set(names)), "工程包含重复文件")
        require("manifest.json" in names and all(name == "manifest.json" or name.startswith("resources/")
                                                for name in names), "工程包文件范围错误")
        raw_manifest = archive.read("manifest.json")
        require(workspace.bridge._token.encode() not in raw_manifest, "工程包含会话凭据")
        packaged = json.loads(raw_manifest)
        references = resource_references(packaged)
        require(len(references) == len(resource_references(original)), "工程包遗漏当前或历史资源")
        for owner, field, digest_field in references:
            require(owner[field] in names, "工程包漏装资源")
            require(hashlib.sha256(archive.read(owner[field])).hexdigest() == owner[digest_field], "包内哈希不符")
    migrated = EarthworkWorkspace(resource_root=destination)
    try:
        restored = migrated.import_package(package)
        require(migrated._input_hash() == original_hash, "搬迁改变逻辑输入指纹")
        require(restored["result_status"] == "DISCONNECTED", "离线恢复未经模型核验就认可 READY")
        for key in ("rows", "totals"):
            require(restored["last_result"][key] == original["last_result"][key], "搬迁改变冻结量表")
        entries = []
        for owner, field, digest_field in resource_references(restored):
            path = Path(owner[field]).resolve()
            require(path.is_relative_to(destination.resolve()) and str(path) not in source_paths, "资源未迁移")
            require(file_hash(path) == owner[digest_field], "搬迁资源哈希错误")
            entries.append({"field": field, "path": str(path), "sha256": owner[digest_field]})
        corrupt = package.with_name(package.stem + "-corrupt.qxearth")
        try:
            with zipfile.ZipFile(package) as source, zipfile.ZipFile(corrupt, "w") as target:
                resource_name = next(name for name in source.namelist() if name.startswith("resources/"))
                for name in source.namelist():
                    raw = source.read(name)
                    target.writestr(name, raw + b"tampered" if name == resource_name else raw)
            prior = migrated.to_dict()
            try:
                migrated.import_package(corrupt)
            except ValueError as error:
                require("校验失败" in str(error), "损坏包因非预期原因被拒绝：" + str(error))
            else:
                raise AssertionError("篡改资源包被错误接收")
            require(migrated.to_dict() == prior, "拒收损坏包时改变现有工程")
        finally:
            if corrupt.exists():
                corrupt.unlink()
        return migrated, {"path": str(package), "sha256": file_hash(package), "resources": entries,
                          "input_hash_before": original_hash, "input_hash_after": migrated._input_hash(),
                          "corrupt_resource_rejected": True}, source_paths
    except Exception:
        migrated.close()
        raise


def run(output, *, runner=None, rhino_system=r"F:\Program Files\Rhino 8\System"):
    output = Path(output).resolve()
    require(not output.exists() or not any(output.iterdir()), "验收输出目录必须为空，避免复用旧成功文件")
    output.mkdir(parents=True, exist_ok=True)
    snapshot = json.loads((ROOT / "integrations/rhino8/testcases/circular_culvert.json").read_text(encoding="utf-8"))
    workspace = EarthworkWorkspace(resource_root=output / "resources")
    workspace.set_assets(snapshot["assets"])
    workspace.data["settings"].update(snapshot["settings"])
    workspace.data["settings"]["test_only"] = True
    discovery = workspace.start_bridge()
    report = {"started_at": datetime.now(timezone.utc).isoformat(), "test_only": True,
              "desktop_visual_acceptance": False, "packaged_desktop_acceptance": False,
              "native_runtime": "RhinoCore / HTTP / 独立计算进程", "checks": {}, "artifacts": {}}
    started, process = time.monotonic(), None

    def passed(label, evidence=None):
        report["checks"][label] = True
        if evidence is not None:
            report.setdefault("evidence", {})[label] = evidence
        atomic_json(output / "bridge-acceptance.json", report)
        print(label + ": PASS", flush=True)

    def independent_check(label, action):
        """独立核验失败仍保留失败结论，再继续其它互不依赖的检查。"""
        try:
            action()
        except (AssertionError, ValueError) as error:
            report["checks"][label] = False
            report.setdefault("failures", {})[label] = str(error)
            atomic_json(output / "bridge-acceptance.json", report)
            print(label + ": FAIL: " + str(error), flush=True)

    def wait(predicate, label, seconds=90, *, record=True):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            result = predicate()
            if result:
                if record:
                    passed(label)
                return result
            if process is not None and process.poll() is not None:
                raise RuntimeError("Rhino 内核提前退出：" + str(process.returncode))
            status = workspace.status()
            if status["job_state"] == "FAILED":
                raise RuntimeError(status["message"])
            failures = [event for event in status["events"] if event["event"] == "failure"]
            if failures:
                raise RuntimeError(failures[-1].get("message", "Rhino 命令失败"))
            time.sleep(0.04)
        raise TimeoutError(label + " 超时；" + workspace.status().get("message", ""))

    def native(command, **payload):
        path = output / "native-command.json"
        wait(lambda: not path.exists(), "等待原生命令消费", 15, record=False)
        atomic_json(path, {"command": command, **payload})

    def inspect():
        path = output / "native-inspection.json"
        if path.exists():
            path.unlink()
        native("inspect")
        wait(path.is_file, "读取原生文档", 15, record=False)
        data = json.loads(path.read_text(encoding="utf-8"))
        require(isinstance(data.get("published_objects"), list) and "worker_running" in data,
                "原生运行器缺少对象指纹或任务状态，请重建配套运行器")
        return data

    def acknowledged(command_id, label):
        wait(lambda: any(item["command_id"] == command_id and item.get("acknowledged")
                         for item in workspace.bridge._commands), label, 30, record=False)

    def event_after(name, sequence):
        return next((event for event in workspace.status()["events"]
                     if event["event"] == name and event["id"] > sequence), None)

    def section_check(station, label):
        sequence = workspace._event_sequence
        acknowledged(workspace.section(station, "synthetic-a1"), label)
        event = wait(lambda: event_after("section_created", sequence), label, 20, record=False)
        require(inspect()["section_curves"] > 0, "真实剖切未生成曲线")
        for role in ("cut", "backfill", "embankment"):
            close_number(event["areas"][role], workspace.data["last_result"]["totals"][role + "_volume"] / 20,
                         f"桩号 {station} 的 {role} 剖切面积", absolute=1e-5, relative=1e-6)
        passed(label, {"station": station, "areas": event["areas"]})

    def export_dxf(label):
        result, target = workspace.data["last_result"], output / (label + ".dxf")
        sequence = workspace._event_sequence
        command = workspace.bridge.enqueue("export_dxf", {
            "result_id": result["result_id"], "model_path": result["model_path"],
            "model_sha256": result["model_sha256"], "output_path": str(target)})
        acknowledged(command, label)
        event = wait(lambda: event_after("dxf_exported", sequence), label, 30, record=False)
        require(event["result_id"] == result["result_id"] and Path(event["output_path"]).resolve() == target,
                "DXF 完成事件的成果身份或路径错误")
        evidence = check_dxf(target, result)
        evidence.update(result_id=result["result_id"], source_model_sha256=result["model_sha256"])
        report["artifacts"][label] = evidence
        passed(label)

    source_runner = Path(runner or ROOT / "integrations/rhino8/build/QxNativeRunner.exe").resolve()
    try:
        # 固定本次验收的二进制，避免并行重建改变被测版本或遭文件占用。
        runtime = output / "native_runtime"
        runtime.mkdir()
        for name in (source_runner.name, "QxEarthwork.Rhino8.rhp", "plugin-manifest.json"):
            shutil.copy2(source_runner.parent / name, runtime / name)
        native_runner = runtime / source_runner.name
        report["runtime_evidence"] = {"source_directory": str(source_runner.parent),
            "runner_sha256": file_hash(native_runner), "plugin_sha256": file_hash(runtime / "QxEarthwork.Rhino8.rhp"),
            "manifest_sha256": file_hash(runtime / "plugin-manifest.json")}
        with (output / "native.log").open("wb") as log:
            process = subprocess.Popen([str(native_runner), str(rhino_system), "bridge", discovery, str(output)],
                                       stdout=log, stderr=subprocess.STDOUT, cwd=ROOT)
            wait(lambda: workspace.status()["connected"], "connect")
            workspace.request_terrain(ROOT / "integrations/rhino8/testcases/flat_terrain_test.dxf")
            wait(lambda: bool(workspace.data["terrain"]), "native_dxf_terrain")
            workspace.create_job()
            wait(lambda: workspace.status()["job_state"] == "READY", "publish")
            wait(lambda: not any(item["type"] == "publish" and not item.get("acknowledged")
                                 for item in workspace.bridge._commands), "publish_ack", 20)
            initial = inspect()
            require(initial["published"] > 0 and initial["published_objects"], "Rhino 没有已发布模型")
            require(workspace.data["last_result"].get("test_only") is True, "合成成果 TEST 标签未冻结")
            report["result"] = copy.deepcopy(workspace.data["last_result"])
            acknowledged(workspace.select("synthetic-a1"), "选中模型")
            require(inspect()["selected"] > 0, "量表选择未选中 Rhino 对象")
            passed("table_to_model")
            section_check(10.125, "brep_section_interior_area")
            for station, label in ((10.0, "brep_section_segment_boundary_area"),
                                   (0.0, "brep_section_start_area"), (20.0, "brep_section_end_area")):
                independent_check(label, lambda station=station, label=label: section_check(station, label))
            acknowledged(workspace.show_stage("cut"), "显示开挖阶段")
            stage_objects = inspect()["published_objects"]
            require(any(item["role"] == "cut" and not item["is_hidden"] for item in stage_objects)
                    and all(item["is_hidden"] == (item["role"] != "cut") for item in stage_objects),
                    "开挖阶段没有只显示对应的已发布实体")
            acknowledged(workspace.show_stage("all"), "显示全部阶段")
            require(all(not item["is_hidden"] for item in inspect()["published_objects"]),
                    "全部阶段没有恢复全部已发布实体")
            passed("stage_visibility")

            # 确认原生任务确实开始，然后检查取消未改写文档、文件或量表。
            before_cancel = inspect()
            old_result = copy.deepcopy(workspace.data["last_result"])
            old_model_hash = file_hash(old_result["model_path"])
            job_id = workspace.create_job()
            wait(lambda: workspace.status()["job_state"] == "RUNNING" and (workspace.status()["progress"] or 0) > 0,
                 "native_job_running_before_cancel", 30)
            require(inspect()["worker_running"] is True, "取消前原生任务已结束，不能证明运行中取消")
            cancel_started = time.monotonic()
            workspace.cancel_job(job_id)
            cancel_command = next(item["command_id"] for item in workspace.bridge._commands
                                  if item["type"] == "cancel" and item["payload"].get("job_id") == job_id)
            acknowledged(cancel_command, "取消命令确认")
            after_cancel = wait(lambda: (lambda data: data if not data["worker_running"] else None)(inspect()),
                                "取消后原生任务退出", 20, record=False)
            require(workspace.status()["job_state"] == "CANCELLED" and workspace.status()["result_status"] == "READY",
                    "取消状态错误或旧发布结果失效")
            require(after_cancel["published_objects"] == before_cancel["published_objects"], "取消改变 Rhino 发布对象")
            require(workspace.data["last_result"] == old_result, "取消覆盖旧发布量表")
            require(file_hash(old_result["model_path"]) == old_model_hash, "取消改写旧模型资源")
            require(not (workspace.resource_root / "state/pending_commit.json").exists(), "取消残留待提交记录")
            passed("running_cancel_keeps_published_model", {"job_id": job_id, "seconds": time.monotonic() - cancel_started,
                    "published_objects": len(after_cancel["published_objects"]), "model_sha256": old_model_hash,
                    "result_id": old_result["result_id"]})

            prior_client = workspace.bridge.client["client_id"]
            native("save_reopen")
            # 文档重开期间允许客户端暂时断开，仍须等到不同身份的新客户端真正连接。
            wait(lambda: bool(workspace.bridge.client) and workspace.bridge.client["client_id"] != prior_client,
                 "rhino_document_reopen", 30)
            require(workspace.data["result_status"] == "READY", "重开3DM后未通过模型身份核验")
            require(inspect()["published_objects"] == before_cancel["published_objects"], "重开3DM改变发布模型")
            passed("geometry_reverified_after_reopen")
            saved, saved_root, prior_session = workspace.to_dict(), workspace.resource_root, workspace.bridge.session_id
            workspace.close()
            workspace = EarthworkWorkspace(data=saved, resource_root=saved_root)
            require(workspace.data["result_status"] == "DISCONNECTED", "主工作区重启未经握手就认可 READY")
            discovery = workspace.start_bridge()
            require(workspace.bridge.session_id != prior_session, "重启没有新建连接会话")
            native("reconnect", discovery_path=discovery)
            wait(lambda: workspace.status()["connected"] and workspace.data["result_status"] == "READY",
                 "workspace_restart_reverified", 30)
            require(inspect()["published_objects"] == before_cancel["published_objects"], "重连改变发布几何")

            report["artifacts"]["quantity_excel"] = check_excel(workspace.data["last_result"], output / "联动验收工程量.xlsx")
            passed("excel_rows_totals_and_test_label")
            export_dxf("native_model_export")
            original_result = copy.deepcopy(workspace.data["last_result"])
            migrated, package_report, original_resources = check_package(
                workspace, output / "联动验收.qxearth", output / "relocated_resources")
            report["artifacts"]["project_package"] = package_report
            passed("package_resources_relocated_and_hash_verified")
            workspace.close()
            workspace = migrated
            # 只移动本次空目录中创建的资源，使旧绝对路径确实不可读。
            offline = output / "resources-offline"
            require(saved_root.resolve() == (output / "resources").resolve() and saved_root.resolve().is_relative_to(output)
                    and offline.resolve().is_relative_to(output) and not offline.exists(), "资源离线超出验收目录")
            saved_root.rename(offline)
            require(all(not Path(path).exists() for path in original_resources), "原资源仍可读，未形成真实搬迁测试")
            discovery = workspace.start_bridge()
            native("reconnect", discovery_path=discovery)
            wait(lambda: workspace.status()["connected"] and workspace.data["result_status"] == "READY",
                 "relocated_workspace_reverified_without_original_files", 30)
            require(inspect()["published_objects"] == before_cancel["published_objects"], "搬迁重连改变既有模型")
            report["artifacts"]["relocated_quantity_excel"] = check_excel(workspace.data["last_result"], output / "迁移后工程量.xlsx")
            export_dxf("relocated_native_model_export")
            workspace.create_job()
            wait(lambda: workspace.status()["job_state"] == "READY", "recalculate_using_relocated_resources")
            wait(lambda: not any(item["type"] == "publish" and not item.get("acknowledged")
                                 for item in workspace.bridge._commands), "relocated_publish_ack", 20)
            for field in VOLUME_KEYS:
                close_number(workspace.data["last_result"]["totals"][field], original_result["totals"][field],
                             "搬迁后重新计算 " + field, absolute=1e-5, relative=1e-8)
            passed("recalculated_quantities_unchanged")
            atomic_json(output / "project.json", workspace.to_dict())
            report["result"] = copy.deepcopy(workspace.data["last_result"])
            native("mutate")
            wait(lambda: workspace.data["result_status"] == "STALE", "manual_model_edit_invalidates", 10)
            report["passed"] = bool(report["checks"]) and all(report["checks"].values())
            if not report["passed"]:
                report["error"] = "独立核验失败：" + "；".join(report.get("failures", {}).values())
    except Exception as error:
        report["passed"], report["error"] = False, str(error)
        raise
    finally:
        if process is not None and process.poll() is None:
            try:
                atomic_json(output / "native-command.json", {"command": "stop"})
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        workspace.close()
        report.update(duration_seconds=time.monotonic() - started, completed_at=datetime.now(timezone.utc).isoformat())
        if process is not None:
            report["native_exit_code"] = process.returncode
            if process.returncode != 0:
                report["passed"] = False
                report.setdefault("error", "Rhino 运行器未正常退出")
        atomic_json(output / "bridge-acceptance.json", report)
    require(report["passed"], report.get("error", "联动验收失败"))
    return report


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    parser.add_argument("--runner", help="指定完整插件目录内的 QxNativeRunner.exe")
    parser.add_argument("--rhino-system", default=r"F:\Program Files\Rhino 8\System")
    options = parser.parse_args()
    run(options.output, runner=options.runner, rhino_system=options.rhino_system)
