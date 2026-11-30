"""Compare fixed terrain meshes at identical workbook IP-polyline probes.

This is a terrain source check, not a design alignment or quantity calculation.
Source IP radii remain unresolved and are explicitly recorded in the report.
"""
from __future__ import annotations

import argparse
import csv
import gc
import json
import math
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from 土石方计算.adapters.source_adapters import load_batch_sample
from 土石方计算.core.tin_interpolator import TINInterpolator
from 土石方计算.io.independent_terrain import load_terrain
from 土石方计算.models.terrain import TINModel


def corridor_subset(tin, xy):
    """Keep original faces whose XY bounds touch a thin IP probe corridor.

    Selection is a conservative superset. No vertex is moved or retriangulated.
    An entire dense survey's point-location tree is unnecessary for this check.
    """
    import shapely
    corridor = shapely.LineString(xy).buffer(1.0)
    shapely.prepare(corridor)
    kept = []
    for start in range(0, len(tin.triangles), 100_000):
        faces = tin.triangles[start:start+100_000]
        coords = tin.points[faces, :2]
        low, high = coords.min(axis=1), coords.max(axis=1)
        bounds = shapely.box(low[:, 0], low[:, 1], high[:, 0], high[:, 1])
        relevant = shapely.intersects(corridor, bounds)
        if relevant.any():
            kept.append(faces[relevant])
    if not kept:
        return None
    faces = np.concatenate(kept)
    indices, inverse = np.unique(faces, return_inverse=True)
    return TINModel(tin.points[indices].copy(), inverse.reshape(-1, 3))


def compare(workbook, points_mesh, combined_mesh, output, interval=5.0):
    if not math.isfinite(interval) or interval <= 0:
        raise ValueError("地形核对间距必须为正数")
    source = load_batch_sample(workbook)
    records = [row for asset in source["assets"] for row in asset["original_fields"]["records"]]
    probes = []
    for a, b in zip(records, records[1:]):
        start, end = a["derived_chord_station"], b["derived_chord_station"]
        length = end-start
        if length <= 1e-9:
            continue
        count = max(1, math.ceil(length/interval))
        for i in range(count):
            fraction = i/count
            probes.append((start+length*fraction, a["x"]+(b["x"]-a["x"])*fraction,
                           a["y"]+(b["y"]-a["y"])*fraction,
                           a["source_row"], b["source_row"]))
    last = records[-1]
    probes.append((last["derived_chord_station"], last["x"], last["y"],
                   last["source_row"], last["source_row"]))
    xy = np.asarray([[p[1], p[2]] for p in probes])
    results, modes = [], {}
    for name, path in (("points", points_mesh), ("points_and_contours", combined_mesh)):
        print(f"读取并核对地形 {name}", flush=True)
        tin = load_terrain(path)
        metadata = dict(tin.import_report)
        local = corridor_subset(tin, xy)
        del tin
        gc.collect()
        print(f"核对局部原始三角片 {0 if local is None else len(local.triangles)}", flush=True)
        interp = None if local is None else TINInterpolator(local)
        values = np.full(len(xy), np.nan) if interp is None else interp.query_batch(xy)
        covered = np.isfinite(values)
        modes[name] = {"terrain": metadata, "sample_count": len(probes),
                       "original_faces_in_probe_corridor": 0 if local is None else len(local.triangles),
                       "covered_count": int(covered.sum()), "uncovered_count": int((~covered).sum()),
                       "coverage_fraction": float(covered.mean()),
                       "min_ground_elevation": float(values[covered].min()) if covered.any() else None,
                       "max_ground_elevation": float(values[covered].max()) if covered.any() else None}
        results.append(values.copy())
        del interp, local
        gc.collect()
    common = np.isfinite(results[0]) & np.isfinite(results[1])
    difference = results[1][common]-results[0][common]
    report = {"kind": "terrain_source_comparison", "quantity_calculated": False,
              "route_basis": "原表IP折线地形核对；未解析半径，不作为设计线形或工程量依据",
              "source": source["source"], "probe_max_interval_m": interval,
              "route_ip_chord_length_m": probes[-1][0]-probes[0][0], "modes": modes,
              "common_covered_count": int(common.sum()),
              "difference_combined_minus_points_m": None if not len(difference) else {
                  "mean": float(difference.mean()), "mean_absolute": float(np.abs(difference).mean()),
                  "rmse": float(np.sqrt(np.mean(difference**2))),
                  "minimum": float(difference.min()), "maximum": float(difference.max()),
                  "p95_absolute": float(np.quantile(np.abs(difference), .95))}}
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    with (output/"全线IP折线地面高程对比.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream)
        writer.writerow(["IP累计弦长m", "X", "Y", "起源行", "止源行", "点云高程m",
                         "点云加等高线高程m", "联合减点云m", "说明"])
        for i, probe in enumerate(probes):
            a, b = results[0][i], results[1][i]
            writer.writerow([*probe, a if np.isfinite(a) else "缺测", b if np.isfinite(b) else "缺测",
                             b-a if common[i] else "", "地形核对，非设计纵断面"])
    (output/"terrain_mode_comparison.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    print(json.dumps({"output": str(output.resolve()), "modes": {
        k: {f: v[f] for f in ("sample_count", "covered_count", "uncovered_count")} for k, v in modes.items()},
        "differences": report["difference_combined_minus_points_m"]}, ensure_ascii=False), flush=True)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workbook", type=Path, required=True)
    parser.add_argument("--points", type=Path, required=True)
    parser.add_argument("--combined", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--interval", type=float, default=5)
    args = parser.parse_args()
    compare(args.workbook, args.points, args.combined, args.output, args.interval)
