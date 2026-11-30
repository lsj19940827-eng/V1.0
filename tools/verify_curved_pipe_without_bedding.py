"""保留同一曲管无垫层的独立失败重放，不替换原失败案例。

后续原生点核验已证明：本固定无垫层输入未完整包住管体，不能用其失败推断
有效输入的内核支持边界；原 E-P 算术量的包含前提不成立。原生日志保留不变。
见 curve_without_bedding_probe/containment-report.json。
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from 土石方计算.services.construction_templates import prepare_assets
from 土石方计算.services.contracts import content_hash, validate_snapshot

VOLUME_KEYS = ("cut_volume", "backfill_volume", "embankment_volume", "fill_volume")
VALIDATION_KEYS = ("closed_solids", "nonnegative_volumes", "topology_valid", "section_check_passed", "overlap_resolved")


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def decode(data):
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("gb18030", errors="replace")


def prepare(output):
    cases = ROOT / "integrations/rhino8/testcases"
    source_path = cases / "native_curved_siphon.json"
    reference_path = cases / "references/native_curved_siphon.reference.json"
    protected = (source_path, reference_path, cases / "manifest.json")
    before = {str(path): digest(path) for path in protected}
    original = read(source_path)
    reference = read(reference_path)
    require(reference["no_production_boolean_result_used"] is True, "完整管体参考必须独立于生产布尔结果")
    snapshot = deepcopy(original)
    snapshot["snapshot_id"] = "native_curved_siphon_without_bedding_TEST"
    snapshot["test_only"] = True
    source_asset = original["assets"][0]
    asset = snapshot["assets"][0]
    asset["name"] = "TEST 独立补充：同一原生空间曲管，无另计垫层"
    asset["construction"]["bedding_thickness"] = 0.
    asset["test_overrides"]["construction"]["bedding_thickness"] = 0.
    asset["test_overrides"]["profile_id"] = "native_curve_without_bedding_support_probe"
    snapshot["assets"] = prepare_assets(snapshot["assets"], snapshot["settings"])
    asset = snapshot["assets"][0]
    sections = asset["geometry_sections"]
    changed = [key for key in source_asset["construction"] if asset["construction"][key] != source_asset["construction"][key]]
    require(changed == ["bedding_thickness"], "物理施工参数不只改变垫层厚度")
    require(asset["alignment"] == source_asset["alignment"], "必须保持同一完整原生空间轴线")
    require(asset["outer_diameter"] == source_asset["outer_diameter"] and asset["pipe_axes"] == source_asset["pipe_axes"], "外径或管轴发生变化")
    require(asset["permanent_mode"] == "native_pipe", "管体必须仍走完整原生管扫掠")
    require(len(sections) == len(source_asset["geometry_sections"]), "采样断面数发生变化")
    for before_section, after_section in zip(source_asset["geometry_sections"], sections):
        for key in ("station", "origin", "tangent", "lateral", "up", "permanent"):
            require(before_section[key] == after_section[key], "原生曲管的断面或框架发生变化：" + key)
        require(after_section["measured"] == [] and after_section["measured_envelope"] == [], "新案例仍存在另计材料")
        require(all(point[1] <= 100. + 1e-10 for ring in after_section["excavation"] for point in ring), "开挖放样超出平坦地面，不能直接作完整开挖参考")
    alignment = asset["alignment"]
    require(digest(alignment["native_curve_path"]) == alignment["native_curve_sha256"] == reference["source"]["native_curve_sha256"], "原生轴线文件哈希不一致")
    require(alignment["native_curve_id"] == reference["source"]["native_curve_id"], "原生轴线对象不一致")
    snapshot["input_hash"] = content_hash({key: snapshot[key] for key in ("terrain", "assets", "settings", "coordinate_reference")})
    validation = validate_snapshot(snapshot)
    require(validation["valid"], "新冻结快照不满足合同：" + repr(validation))
    spec = importlib.util.spec_from_file_location("independent_ruled_volume", cases / "generate_native_curve_case.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    cut = module.loft_volume(sections, "excavation")
    material = module.loft_volume(sections, "measured")
    require(material == 0., "独立放样材料体积必须为零")
    pipe = reference["quantities"]["native_complete_pipe_volume"]
    # 仅保存原探测的条件算术量；取消垫层会抬高槽底，不能据 M 为空推定 P 包含于 E。
    # 本固定输入的后续原生内点反例已否定该包含条件，不应把此量作为有效回填参考。
    backfill = cut - pipe
    report = {"test_only": True, "desktop_visual_acceptance": False, "performance_benchmark": False,
              "case": snapshot["snapshot_id"], "source_case": "native_curved_siphon.json",
              "original_case_fixed": False, "default_matrix_modified": False,
              "protected_files_before": before, "passed": False,
              "input_summary": {"changed_construction_fields": changed,
                  "bedding_thickness_before_m": source_asset["construction"]["bedding_thickness"],
                  "bedding_thickness_m": 0., "measured_empty_at_every_section": True,
                  "native_curve_id": alignment["native_curve_id"], "native_curve_sha256": alignment["native_curve_sha256"],
                  "native_curve_length_m": alignment["native_curve_length"], "outer_diameter_m": asset["outer_diameter"],
                  "section_count": len(sections), "station_start": sections[0]["station"], "station_end": sections[-1]["station"],
                  "permanent_mode": asset["permanent_mode"], "unchanged_alignment_pipe_axes_and_sections": True,
                  "target_mode": asset["target_mode"], "settings": deepcopy(snapshot["settings"])},
              "reference": {"method": "independent_bilinear_surface_divergence_minus_unbooleaned_complete_native_pipe",
                  "no_production_boolean_result_used": True, "material_volume": material, "complete_native_pipe_volume": pipe,
                  "pipe_reference_file": str(reference_path), "pipe_reference_sha256": digest(reference_path),
                  "scope_condition": "完整P须处于施工开挖E内；不能用本补充案例证明原带垫层相切组合已经支持。",
                  "expected_totals": dict(zip(VOLUME_KEYS, (cut, backfill, 0., backfill)))},
              "actual_totals": None, "native_validation": None}
    save(output / "snapshot.json", snapshot)
    report["snapshot_sha256"] = digest(output / "snapshot.json")
    return snapshot, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    parser.add_argument("--runner", required=True)
    parser.add_argument("--rhino-system", default=r"F:\Program Files\Rhino 8\System")
    parser.add_argument("--timeout", type=float, default=180.)
    args = parser.parse_args()
    output = Path(args.output).resolve()
    require(not output.exists() or not any(output.iterdir()), "补充探测输出目录必须为全新空目录")
    output.mkdir(parents=True, exist_ok=True)
    snapshot, report = prepare(output)
    save(output / "probe-report.json", report)
    runtime = output / "_native_bin"
    runtime.mkdir()
    source = Path(args.runner).resolve().parent
    for name in ("QxNativeRunner.exe", "QxEarthwork.Rhino8.rhp", "plugin-manifest.json"):
        shutil.copy2(source / name, runtime / name)
    hashes = {path.name: digest(path) for path in runtime.iterdir()}
    manifest = read(runtime / "plugin-manifest.json")
    require(manifest["runner_sha256"] == hashes["QxNativeRunner.exe"]
            and manifest["plugin_sha256"] == hashes["QxEarthwork.Rhino8.rhp"], "隔离构建与清单哈希不符")
    report.update(binary_sha256=hashes, binary_source=str(source))
    started = time.perf_counter()
    environment = dict(os.environ)
    environment.pop("QX_GEOMETRY_DIAGNOSTICS", None)
    try:
        process = subprocess.run([str(runtime / "QxNativeRunner.exe"), args.rhino_system, "calculate",
                                  str(output / "snapshot.json"), str(output / "result"), str(ROOT), "curve-no-bedding-probe"],
                                 capture_output=True, timeout=args.timeout, env=environment)
        report["exit_code"] = process.returncode
        (output / "stdout.bin").write_bytes(process.stdout)
        (output / "stderr.bin").write_bytes(process.stderr)
        log = decode(process.stdout) + decode(process.stderr)
        (output / "native.log").write_text(log, encoding="utf-8")
        paths = list((output / "result").glob("result-*.json"))
        report["result_file_count"] = len(paths)
        report["model_file_count"] = len(list((output / "result").glob("earthwork-*.3dm")))
        require(process.returncode == 0, "原生执行失败：" + log[-3000:])
        require(len(paths) == 1, "原生执行未生成唯一结果")
        result = read(paths[0])
        report.update(actual_totals=result["totals"], native_validation=result["validation"],
                      result_path=str(paths[0]), result_sha256=digest(paths[0]), performance=result["performance"])
        require(all(result["validation"].get(key) is True for key in VALIDATION_KEYS), "原生实体或剖切校验未全部通过")
        require(result["input_hash"] == snapshot["input_hash"] and result["engine_sha256"] == hashes["QxNativeRunner.exe"], "冻结输入或执行器身份不一致")
        require(result.get("test_only") is True, "补充探测丢失 TEST 标签")
        model = Path(result["model_path"])
        require(model.is_file() and digest(model) == result["model_sha256"], "原生模型文件哈希错误")
        differences = {key: result["totals"][key] - report["reference"]["expected_totals"][key] for key in VOLUME_KEYS}
        report["reference_differences"] = differences
        require(all(math.isfinite(value) and abs(value) <= .001 for value in differences.values()), "独立参考差异超过既定绝对验收容差")
        require(all(row["validation_status"] == "PASS" for row in result["rows"]), "存在剖切未通过的明细行")
        report.update(passed=True, row_count=len(result["rows"]), model_sha256=result["model_sha256"],
                      supported_scope="本固定轴线、外径、采样和施工参数下的TEST无另计材料组合；不涵盖原带垫层相切案例。")
    except subprocess.TimeoutExpired as error:
        report.update(timed_out=True, error="原生计算超时")
        (output / "native.log").write_text(decode(error.stdout or b"") + decode(error.stderr or b""), encoding="utf-8")
    except (AssertionError, KeyError, ValueError, OSError) as error:
        report.update(passed=False, error=str(error))
    finally:
        report["elapsed_seconds"] = time.perf_counter() - started
        after = {path: digest(path) for path in report["protected_files_before"]}
        report["protected_files_after"] = after
        report["original_case_reference_manifest_unchanged"] = after == report["protected_files_before"]
        if not report["original_case_reference_manifest_unchanged"]:
            report.update(passed=False, protection_error="探测期间受保护文件发生变化")
        save(output / "probe-report.json", report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
