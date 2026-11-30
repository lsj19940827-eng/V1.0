"""双管共沟与独立矩形支墩相交的原生验收；参考量独立作二维集合积分。"""
from copy import deepcopy
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from shapely.geometry import Point, Polygon, box
from shapely.ops import unary_union
from 土石方计算.services.construction_templates import prepare_assets
from 土石方计算.services.contracts import content_hash, validate_snapshot


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def save(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def reference(snapshot, circle_segments):
    pipe, support = snapshot["assets"]
    pipe_section, support_section = pipe["geometry_sections"][0], support["geometry_sections"][0]
    circles = unary_union([Point(rail[0][1], rail[0][2]).buffer(pipe["outer_diameter"] / 2, quad_segs=circle_segments)
                          for rail in pipe["pipe_axes"]])
    ground = box(-100, snapshot["settings"]["base_z"], 100, 100)
    totals = {key: 0. for key in ("cut_volume", "backfill_volume", "embankment_volume", "fill_volume")}
    # X=8、12 是支墩的真实端面；每个开区间均为等截面，可独立按面积乘长度积分。
    for length, sections in ((16., [pipe_section]), (4., [pipe_section, support_section])):
        excavation = unary_union([Polygon(ring) for section in sections for ring in section["excavation"]]).intersection(ground)
        material = unary_union([Polygon(ring) for section in sections for ring in section["measured"]])
        permanent = circles if len(sections) == 1 else circles.union(unary_union([Polygon(r) for r in support_section["permanent"]]))
        fill = excavation.difference(permanent.union(material))
        totals["cut_volume"] += excavation.area * length
        totals["backfill_volume"] += fill.area * length
    totals["fill_volume"] = totals["backfill_volume"]
    overlap = circles.intersection(unary_union([Polygon(r) for r in support_section["permanent"]])).area * 4
    return totals, overlap


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    cases = Path(__file__).resolve().parent
    output = Path(args.output).resolve()
    if output.exists() and any(output.iterdir()):
        raise ValueError("请使用空验收目录")
    output.mkdir(parents=True, exist_ok=True)
    snapshot = json.loads((cases / "circular_siphon_two_pipes.json").read_text(encoding="utf-8"))
    support = json.loads((cases / "box_foundation.json").read_text(encoding="utf-8"))["assets"][0]
    support["asset_id"], support["name"] = "independent-support", "长4米独立矩形TEST支墩"
    support["section"].update(foundation_width=6., foundation_height=.7)
    support["alignment"]["plan_points"] = [{"x": x, "y": 0., "station": x} for x in (8., 12.)]
    support["alignment"]["profile_points"] = [{"station": x, "elevation": 97.} for x in (8., 12.)]
    support["test_overrides"].update(profile_id="two_pipes_intersecting_support_test",
                                    profile_points=deepcopy(support["alignment"]["profile_points"]))
    snapshot["assets"] = prepare_assets([snapshot["assets"][0], support], snapshot["settings"])
    snapshot["snapshot_id"] = "two_pipes_intersecting_support"
    snapshot["input_hash"] = content_hash({key: snapshot[key] for key in ("assets", "settings", "terrain", "coordinate_reference")})
    if not validate_snapshot(snapshot)["valid"]:
        raise ValueError("组合输入合同未通过")
    save(output / "snapshot.json", snapshot)
    coarse, overlap = reference(snapshot, 4096)
    fine, _ = reference(snapshot, 16384)
    convergence = {key: abs(coarse[key] - fine[key]) for key in fine}
    if overlap <= 0 or max(convergence.values()) > 1e-5:
        raise ValueError("未建立正体积相交或独立圆占位参考未收敛")
    binaries = output / "native_bin"
    binaries.mkdir()
    for name in ("QxNativeRunner.exe", "QxEarthwork.Rhino8.rhp", "plugin-manifest.json"):
        shutil.copy2(cases.parent / "build" / name, binaries / name)
    report = {"passed": False, "test_only": True, "reference_method": "independent_shapely_cross_section_boolean_at_x_8_12",
              "reference": fine, "reference_resolution_difference": convergence,
              "pipe_support_intersection_m3": overlap, "snapshot_sha256": digest(output / "snapshot.json"),
              "runner_sha256": digest(binaries / "QxNativeRunner.exe"), "plugin_sha256": digest(binaries / "QxEarthwork.Rhino8.rhp")}
    started = time.perf_counter()
    try:
        with (output / "native.log").open("wb") as log:
            process = subprocess.run([str(binaries / "QxNativeRunner.exe"), r"F:\Program Files\Rhino 8\System", "calculate",
                str(output / "snapshot.json"), str(output / "result"), str(cases)], stdout=log, stderr=subprocess.STDOUT, timeout=180)
        report["exit_code"] = process.returncode
        if process.returncode:
            raise RuntimeError("双管与支墩相交的原生施工算例失败，见 native.log")
        results = list((output / "result").glob("result-*.json"))
        if len(results) != 1:
            raise RuntimeError("没有唯一完整成果")
        result = json.loads(results[0].read_text(encoding="utf-8"))
        differences = {key: result["totals"][key] - fine[key] for key in fine}
        validations = all(result["validation"].get(key) is True for key in
                         ("closed_solids", "nonnegative_volumes", "topology_valid", "section_check_passed", "overlap_resolved"))
        common = [row for row in result["rows"] if set(row["participants"]) == {"synthetic-a1", "independent-support"}]
        report.update(totals=result["totals"], differences=differences, validation=result["validation"],
                      result_path=str(results[0]), result_sha256=digest(results[0]), model_sha256=digest(result["model_path"]),
                      common_cell_count=len(common), passed=validations and bool(common) and result.get("test_only") is True
                      and max(abs(value) for value in differences.values()) < 0.001)
    except (RuntimeError, subprocess.TimeoutExpired) as error:
        report["error"] = str(error)
    finally:
        report["wall_seconds"] = time.perf_counter() - started
        save(output / "pipe-support-acceptance.json", report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
