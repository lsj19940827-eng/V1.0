#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Verify the independent earthwork path against fixed TIN topology.

The real workbooks provide route XY and hydraulic parameters, not a complete
construction design. All excavation elevations and slopes selected here are
explicitly labelled algorithm-validation examples, never design quantities.
The reference clips individual triangles using a small independent convex
clipper and integrates their affine elevation fields; it does not call the
production profile cutter, site calculator, GEOS, or a new triangulator.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sys
import time

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def polygon_area(points) -> float:
    p = np.asarray(points, dtype=float)
    if len(p) < 3:
        return 0.0
    p = p - p[0]
    return float(np.sum(p[:, 0] * np.roll(p[:, 1], -1)
                        - p[:, 1] * np.roll(p[:, 0], -1)) / 2.0)


def clip_halfplane(points, value) -> list[np.ndarray]:
    """Sutherland-Hodgman clip to value(x,y)>=0, preserving affine edges."""
    result = []
    if not len(points):
        return result
    previous = np.asarray(points[-1], dtype=float)
    dp = float(value(previous))
    for point in points:
        current = np.asarray(point, dtype=float)
        dc = float(value(current))
        before, after = dp >= 0.0, dc >= 0.0
        if before != after:
            result.append(previous + (current - previous) * dp / (dp - dc))
        if after:
            result.append(current)
        previous, dp = current, dc
    return result


def clip_convex(subject, boundary):
    boundary = np.asarray(boundary, dtype=float)
    if polygon_area(boundary) < 0:
        boundary = boundary[::-1]
    result = [np.asarray(p, dtype=float) for p in subject]
    for a, b in zip(boundary, np.roll(boundary, -1, axis=0)):
        edge = b - a
        result = clip_halfplane(result, lambda p, a=a, e=edge:
                                e[0] * (p[1] - a[1]) - e[1] * (p[0] - a[0]))
        if not result:
            break
    return result


def affine_polygon_integral(points, field) -> float:
    """Exact integral of a linear field over a convex polygon."""
    if len(points) < 3:
        return 0.0
    origin = np.asarray(points[0], dtype=float)
    total = 0.0
    for first, second in zip(points[1:-1], points[2:]):
        a, b = np.asarray(first), np.asarray(second)
        area = abs(float(np.linalg.det(np.array([a - origin, b - origin])))) / 2
        total += area * (field(origin) + field(a) + field(b)) / 3
    return float(total)


def candidate_triangles(tin, low, high):
    """Scan bounds in chunks without materializing a multimillion-face XYZ array."""
    points, faces = np.asarray(tin.points), np.asarray(tin.triangles)
    found = []
    for start in range(0, len(faces), 100_000):
        xy = points[faces[start:start + 100_000], :2]
        local = np.flatnonzero(np.all(xy.max(axis=1) >= low, axis=1)
                               & np.all(xy.min(axis=1) <= high, axis=1))
        if len(local):
            found.append(local + start)
    return np.concatenate(found) if found else np.empty(0, dtype=int)


def local_terrain(tin, boundary):
    """Subset exact original faces; do not triangulate, resample, or move vertices."""
    from 土石方计算.models.terrain import TINModel
    bounds = np.asarray(boundary)
    ids = candidate_triangles(tin, bounds.min(axis=0), bounds.max(axis=0))
    faces = np.asarray(tin.triangles)[ids]
    used, inverse = np.unique(faces, return_inverse=True)
    result = TINModel(points=np.asarray(tin.points)[used].copy(),
                      triangles=inverse.reshape(-1, 3), source_files=list(tin.source_files))
    result.original_face_indices = ids
    result.original_vertex_indices = used
    return result


def reference_tin_plane(tin, boundary, elevation) -> dict:
    """Independent exact cut/fill integral of TIN vs horizontal plane.

    `coverage_area` is the sum of clipped triangle areas, suitable for a valid,
    nonoverlapping terrain mesh. A missing strip cannot be silently extrapolated.
    XY calculations are translated before clipping to retain survey precision.
    """
    boundary = np.asarray(boundary, dtype=float)
    if boundary.shape[0] < 3 or not np.isfinite(boundary).all():
        raise ValueError("Reference boundary needs finite convex coordinates")
    origin = boundary[0]
    local_boundary = boundary - origin
    xyz = np.asarray(tin.points, dtype=float)
    triangles = np.asarray(tin.triangles, dtype=int)
    lo, hi = boundary.min(axis=0), boundary.max(axis=0)
    ids = candidate_triangles(tin, lo, hi)
    cut = fill = coverage = 0.0
    used = 0
    for index in ids:
        points = xyz[triangles[index]]
        xy = points[:, :2] - origin
        determinant = np.linalg.det(np.column_stack([xy, np.ones(3)]))
        if abs(determinant) < 1e-12:
            continue
        clipped = clip_convex(xy, local_boundary)
        area = abs(polygon_area(clipped))
        if area <= 1e-12:
            continue
        coefficient = np.linalg.solve(np.column_stack([xy, np.ones(3)]),
                                      points[:, 2] - float(elevation))
        field = lambda p, c=coefficient: float(c[0] * p[0] + c[1] * p[1] + c[2])
        cut_polygon = clip_halfplane(clipped, field)
        fill_polygon = clip_halfplane(clipped, lambda p: -field(p))
        cut += affine_polygon_integral(cut_polygon, field)
        fill -= affine_polygon_integral(fill_polygon, field)
        coverage += area
        used += 1
    requested = abs(polygon_area(boundary))
    return {"cut_volume": cut, "fill_volume": fill,
            "coverage_area": coverage, "requested_area": requested,
            "coverage_fraction": coverage / requested if requested else 0,
            "triangle_count": used}


def reference_line_pieces(tin, origin, direction, low, high) -> list[tuple]:
    """Intersect a survey line with each finite triangle using halfplanes."""
    origin = np.asarray(origin, dtype=float)
    direction = np.asarray(direction, dtype=float)
    direction /= np.linalg.norm(direction)
    xyz = np.asarray(tin.points, dtype=float)
    triangles = np.asarray(tin.triangles, dtype=int)
    end = np.array([origin + low * direction, origin + high * direction])
    ids = candidate_triangles(tin, end.min(axis=0), end.max(axis=0))
    result = []
    for index in ids:
        points = xyz[triangles[index]]
        local = points[:, :2] - origin
        if polygon_area(local) < 0:
            local = local[::-1]
            points = points[::-1]
        a, b = float(low), float(high)
        for start, finish in zip(local, np.roll(local, -1, axis=0)):
            e = finish - start
            c = e[1] * start[0] - e[0] * start[1]
            d = e[0] * direction[1] - e[1] * direction[0]
            if abs(d) < 1e-13:
                if c < -1e-8:
                    a, b = 1, 0
                    break
            elif d > 0:
                a = max(a, -c / d)
            else:
                b = min(b, -c / d)
        if b - a <= 1e-9:
            continue
        matrix = np.column_stack([local, np.ones(3)])
        if abs(np.linalg.det(matrix)) < 1e-12:
            continue
        c = np.linalg.solve(matrix, points[:, 2])
        gradient = float(c[:2] @ direction)
        result.append((a, b, gradient * a + c[2], gradient * b + c[2], int(index)))
    return sorted(result)


def reference_line_value(pieces, offset):
    values = [za + (zb - za) * (offset - a) / (b - a)
              for a, b, za, zb, _ in pieces if a - 1e-7 <= offset <= b + 1e-7]
    return float(np.mean(values)) if values else float("nan")


def verify_profile(tin, origin, direction, low, high) -> dict:
    from 土石方计算.core.tin_interpolator import TINInterpolator
    line = TINInterpolator(tin).section_line(origin, direction, low, high, sample_step=2.0)
    if not all(math.isfinite(z) for _, z in line):
        raise ValueError("Selected reference profile is not completely covered")
    pieces = reference_line_pieces(tin, origin, direction, low, high)
    offsets = np.array([x for x, _ in line])
    production = np.array([z for _, z in line])
    probes = sorted({low, high, *offsets,
                     *(a for a, _, _, _, _ in pieces),
                     *(b for _, b, _, _, _ in pieces)})
    oracle = np.array([reference_line_value(pieces, x) for x in probes])
    actual = np.interp(probes, offsets, production)
    if not np.isfinite(oracle).all():
        raise ValueError("Independent profile reference found a terrain gap")
    error = float(np.max(np.abs(actual - oracle)))
    if error > 1e-6:
        raise AssertionError(f"Exact profile dropped a terrain fold: {error} m")
    return {"max_height_error_m": error, "production_point_count": len(line),
            "reference_triangle_intervals": len(pieces), "probe_count": len(probes),
            "ground_relief_m": float(np.ptp(oracle)), "passed": True}


def read_route(path: Path) -> tuple[list, dict]:
    from openpyxl import load_workbook
    workbook = load_workbook(path, read_only=True, data_only=True)
    sheet = workbook["导入模板"]
    headers = list(next(sheet.iter_rows(min_row=2, max_row=2, values_only=True)))
    x_column, y_column = headers.index("X"), headers.index("Y")
    rows, station = [], float(sheet["H1"].value or 0)
    last = None
    for number, values in enumerate(sheet.iter_rows(min_row=3, values_only=True), 3):
        try:
            xy = float(values[x_column]), float(values[y_column])
        except (TypeError, ValueError):
            continue
        if not all(math.isfinite(value) for value in xy):
            continue
        if last:
            station += math.dist(last, xy)
        rows.append((station, *xy, number))
        last = xy
    info = {"path": str(path.resolve()), "sha256": file_hash(path),
            "coordinate_count": len(rows), "coordinate_semantics": "原表坐标累计弦长；未替代施工曲线桩号",
            "initial_water_level": sheet["F1"].value,
            "formal_invert_elevation_present": any("底高程" in str(v) or "管轴高程" in str(v)
                                                   for v in headers),
            "missing_formal_design": ["逐桩渠底/管轴高程", "施工结构外包", "施工开挖边坡与工作面"]}
    workbook.close()
    return rows, info


def rectangle(origin, tangent, length, width):
    o, t = np.asarray(origin), np.asarray(tangent)
    n = np.array([-t[1], t[0]])
    return np.array([o - n * width / 2, o + t * length - n * width / 2,
                     o + t * length + n * width / 2, o + n * width / 2])


def select_reach(tin, rows, max_length=160.0):
    candidates = []
    for first, second in zip(rows, rows[1:]):
        start, end = np.array(first[1:3]), np.array(second[1:3])
        distance = np.linalg.norm(end - start)
        if distance >= 70:
            candidates.append((float(distance), first, second))
    for distance, first, second in sorted(candidates, reverse=True)[:50]:
        length = min(float(max_length), distance * 0.8)
        tangent = (np.array(second[1:3]) - first[1:3]) / distance
        margin = (distance - length) / 2
        origin = np.array(first[1:3]) + tangent * margin
        boundary = rectangle(origin, tangent, length, 60)
        reference = reference_tin_plane(tin, boundary, 0)
        if abs(reference["coverage_fraction"] - 1.0) <= 1e-6:
            return {"origin": origin, "tangent": tangent, "length": length,
                    "start_station": first[0] + margin,
                    "source_rows": [first[3], second[3]], "coverage": reference}
    raise ValueError("No fully covered real route reach found at 60 m swath; no extrapolation allowed")


def result_dictionary(result):
    return result.to_dict() if hasattr(result, "to_dict") else dict(result)


def check_daylight(result):
    """Check both real ground intersections of every saved sloped section."""
    errors = []
    for section in result.sections + result.mid_sections:
        boundary = section.excavation_boundary
        if not boundary:
            raise AssertionError("Sloped section has no excavation boundary")
        ground = np.asarray(section.ground_points)
        for offset in (min(x for x, _ in boundary), max(x for x, _ in boundary)):
            endpoints = [z for x, z in boundary if abs(x-offset) <= 1e-7]
            if not ground[0, 0]-1e-7 <= offset <= ground[-1, 0]+1e-7:
                raise AssertionError("Daylight extends outside measured ground")
            elevation = float(np.interp(offset, ground[:, 0], ground[:, 1]))
            errors.extend(abs(z-elevation) for z in endpoints)
    maximum = float(max(errors))
    if maximum > 1e-6:
        raise AssertionError(f"Excavation slope did not daylight on ground: {maximum} m")
    return {"checked_endpoints": len(errors), "max_ground_error_m": maximum, "passed": True}


def calculation_code_binding():
    module_paths = [ROOT / "土石方计算" / sub for sub in [
        "core/profile_cutter.py", "core/tin_interpolator.py", "core/terrain_sections.py",
        "core/cross_section.py", "core/volume_calculator.py", "core/construction_geometry.py",
        "models/alignment.py", "models/section.py", "models/terrain.py",
        "services/independent_calculator.py", "services/independent_project.py",
        "core/site_excavation.py", "io/independent_terrain.py",
        "io/independent_model_exporter.py"]]
    module_paths.extend([Path(__file__), ROOT / "tools/terrain_mesh_reader/reader.py",
                         ROOT / "tools/terrain_mesh_reader/Program.cs"])
    return {str(p.relative_to(ROOT)): file_hash(p) for p in module_paths if p.exists()}


def reader_binary_binding():
    directory = ROOT / "tools/terrain_mesh_reader/bin"
    return {p.name: file_hash(p) for p in directory.glob("*") if p.is_file()}


def run(output: Path, terrain: Path, workbook: Path, max_reach_length=160.0) -> dict:
    code_binding = calculation_code_binding()
    binary_binding = reader_binary_binding()
    from 土石方计算.io.independent_terrain import load_terrain
    from 土石方计算.models.alignment import Alignment
    from 土石方计算.models.section import DesignProfile, ExcavationSlope, SlopeGrade
    from 土石方计算.services.independent_calculator import (
        calculate_linear, calculate_site, LinearCalculationConfig, ConstructionSection,
        SiteExcavationConfig,
    )
    from shapely.geometry import Polygon

    started = time.perf_counter()
    output.mkdir(parents=True, exist_ok=True)
    terrain_source_hash = file_hash(terrain)
    tin = load_terrain(terrain)
    source_metadata = dict(getattr(tin, "import_report", {}))
    original_counts = len(tin.points), len(tin.triangles)
    original_z_range = float(np.min(tin.points[:, 2])), float(np.max(tin.points[:, 2]))
    rows, input_info = read_route(workbook)
    if not math.isfinite(max_reach_length) or max_reach_length <= 0:
        raise ValueError("Validation reach length must be positive and finite")
    reach = select_reach(tin, rows, max_reach_length)
    origin, tangent, length = reach["origin"], reach["tangent"], reach["length"]
    tin = local_terrain(tin, rectangle(origin, tangent, length, 62))
    normal = np.array([-tangent[1], tangent[0]])
    s0 = reach["start_station"]
    alignment = Alignment.from_station_table([(s0, *origin), (s0 + length, *(origin + length * tangent))])
    profile_reports = [verify_profile(tin, origin + tangent * length * fraction, normal, -30, 30)
                       for fraction in (0, .25, .5, .75, 1)]
    boundary = rectangle(origin, tangent, length, 8)
    nearby_ids = candidate_triangles(tin, boundary.min(axis=0), boundary.max(axis=0))
    bottom = float(np.asarray(tin.points)[np.asarray(tin.triangles)[nearby_ids], 2].min() - 2)
    reference = reference_tin_plane(tin, boundary, bottom)
    linear = calculate_linear(tin, alignment, LinearCalculationConfig(
        design_profile=DesignProfile(station_elevation_table={s0: bottom, s0 + length: bottom}),
        section=ConstructionSection(section_type="rectangular_trench", bottom_width=8, height=1),
        slope_config=ExcavationSlope(s0, s0 + length,
            [SlopeGrade(0, math.inf, 0)], [SlopeGrade(0, math.inf, 0)]),
        left_width=30, right_width=30, initial_interval=20,
        relative_tolerance=0.0005, absolute_tolerance=0.01, max_refinements=10))
    linear_data = result_dictionary(linear)
    site = calculate_site(tin, SiteExcavationConfig(
        bottom_boundary=Polygon(boundary), bottom_elevation=bottom,
        grades=[SlopeGrade(ratio=0, height=math.inf, berm_width=0)],
        relative_tolerance=.0005, absolute_tolerance=.01, max_refinements=10))
    site_data = result_dictionary(site)
    checks = []
    for name, result in [("linear_vertical_trench", linear), ("site_vertical_excavation", site)]:
        cut = float(result.excavation_volume)
        error = abs(cut - reference["cut_volume"])
        tolerance = max(.05, reference["cut_volume"] * .001)
        checks.append({"name": name, "actual_cut_m3": cut,
                       "reference_cut_m3": reference["cut_volume"], "absolute_error_m3": error,
                       "allowed_error_m3": tolerance, "converged": bool(result.converged),
                       "passed": bool(result.converged) and error <= tolerance})
    sloped = calculate_linear(tin, alignment, LinearCalculationConfig(
        design_profile=DesignProfile(station_elevation_table={s0: bottom, s0 + length: bottom}),
        section=ConstructionSection(section_type="rectangular_trench", bottom_width=8, height=1),
        slope_config=ExcavationSlope(s0, s0 + length,
            [SlopeGrade(.5, math.inf, 0)], [SlopeGrade(.5, math.inf, 0)]),
        left_width=30, right_width=30, initial_interval=20,
        relative_tolerance=.0005, absolute_tolerance=.01, max_refinements=10))
    sloped_data = result_dictionary(sloped)
    daylight = check_daylight(sloped)
    artifact_hashes = {}
    for name, data in [("linear", linear_data), ("site", site_data), ("sloped_linear", sloped_data)]:
        path = output / f"{name}.json"
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
        reloaded = json.loads(path.read_text(encoding="utf-8"))
        if reloaded != json.loads(json.dumps(data, ensure_ascii=False, allow_nan=False)):
            raise AssertionError(f"JSON readback failed: {name}")
        artifact_hashes[path.name] = file_hash(path)
    if code_binding != calculation_code_binding() or binary_binding != reader_binary_binding():
        raise RuntimeError("Calculation code or reader bytes changed during acceptance; rerun before binding evidence")
    report = {"schema_version": 1, "created_at_utc": datetime.now(timezone.utc).isoformat(),
              "test_only": True, "formal_design_quantity": False,
              "purpose": "真实原生地形和真实路线上的独立算量算法验收；示例设计不代表施工设计",
              "terrain": {"path": str(terrain.resolve()), "sha256": file_hash(terrain),
                          "mesh_index": source_metadata.get("mesh_index"),
                          "units": source_metadata.get("units", "m"),
                          "point_count": original_counts[0], "triangle_count": original_counts[1],
                          "local_point_count": len(tin.points), "local_triangle_count": len(tin.triangles),
                          "z_min": original_z_range[0], "z_max": original_z_range[1],
                          "topology": "读取已保存原生Mesh，未重建网"},
              "route": input_info,
              "reach": {"source_rows": reach["source_rows"], "start_station": s0,
                        "end_station": s0 + length, "origin": origin.tolist(),
                        "tangent": tangent.tolist(), "swath_coverage": reach["coverage"]},
              "example_design": {"bottom_elevation": bottom, "bottom_width": 8,
                                 "height": 1, "sloped_case_ratio": .5,
                                 "provenance": "算法验收自设参数，不是原表设计参数"},
              "profile_checks": profile_reports, "reference": reference,
              "volume_checks": checks,
              "sloped_case": {"converged": bool(sloped.converged),
                              "diagnostics": sloped.diagnostics, "daylight": daylight},
              "output_readback": True,
              "output_sha256": artifact_hashes,
              "source_sha256_unchanged": input_info["sha256"] == file_hash(workbook),
              "terrain_sha256_unchanged": terrain_source_hash == file_hash(terrain),
              "code_sha256": code_binding,
              "reader_sha256": binary_binding,
              "elapsed_seconds": time.perf_counter() - started,
              "passed": all(c["passed"] for c in checks) and bool(sloped.converged)}
    (output / "acceptance.json").write_text(json.dumps(report, ensure_ascii=False, indent=2,
                                                      allow_nan=False), encoding="utf-8")
    if not report["passed"]:
        raise AssertionError("Independent earthwork acceptance failed; inspect acceptance.json")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "outputs/independent_earthwork_20261014")
    parser.add_argument("--terrain", type=Path, default=ROOT / "联动rhino8的测试文件/自动裁剪与高程筛查_20261013/罗寂寺_仅GCD_自动范围地形.3dm")
    parser.add_argument("--workbook", type=Path, default=ROOT / "联动rhino8的测试文件/1  罗寂寺支渠批量计算用表.xlsx")
    parser.add_argument("--max-reach-length", type=float, default=160.0,
                        help="Limit the real test reach without decimating or rebuilding terrain")
    args = parser.parse_args()
    report = run(args.output, args.terrain, args.workbook, args.max_reach_length)
    print(json.dumps({"passed": report["passed"], "terrain": report["terrain"],
                      "checks": report["volume_checks"], "output": str(args.output)}, ensure_ascii=False))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
