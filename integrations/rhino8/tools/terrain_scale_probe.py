"""按实际范围裁分已核对的地形，保留全部范围内坐标和原折线边界交点。"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
import tools.pyinstaller_runtime_wmi_guard  # 避免 Windows 环境信息查询阻塞测试工具。
import numpy as np


def digest(path):
    result = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def records(path):
    with Path(path).open(encoding="utf-8") as stream:
        header = json.loads(next(stream))
        assert header == {"kind": "header", "schema_version": "1.0"}
        for line in stream:
            record = json.loads(line)
            if record["kind"] == "end":
                break
            yield record


def statistics(path):
    low, high = np.full(3, np.inf), np.full(3, -np.inf)
    gcd, lengths, count = [], [], 0
    for record in records(path):
        points = np.asarray(record["points"], dtype=float)
        low, high = np.minimum(low, points.min(axis=0)), np.maximum(high, points.max(axis=0))
        count += len(points)
        if record["kind"] == "point":
            gcd.append(points[0])
        else:
            lengths.append(np.linalg.norm(np.diff(points[:, :2], axis=0), axis=1))
    gcd = np.asarray(gcd)
    midpoint = (low[:2] + high[:2]) / 2
    center = gcd[np.argmin(np.linalg.norm(gcd[:, :2] - midpoint, axis=1))]
    segments = np.concatenate(lengths)
    return {"bounds": [low.tolist(), high.tolist()], "point_count": count,
            "gcd_count": len(gcd), "center_gcd": center.tolist(), "segment_count": len(segments),
            "segment_length_quantiles_m": np.quantile(segments, [0, .01, .1, .5, .9, .99, 1]).tolist()}


def clip_polyline(points, bounds):
    """矩形裁剪只截断原线段，保留内部原顶点；交点高程来自原三维线段。"""
    points = np.asarray(points, dtype=float)
    a, b = points[:-1], points[1:]
    low, high = np.asarray(bounds[0]), np.asarray(bounds[1])
    mask = ((np.maximum(a[:, :2], b[:, :2]) >= low) &
            (np.minimum(a[:, :2], b[:, :2]) <= high)).all(axis=1)
    indices = np.flatnonzero(mask)
    if not len(indices):
        return []
    start, end = a[indices], b[indices]
    delta = end - start
    t0, t1 = np.zeros(len(indices)), np.ones(len(indices))
    for axis in range(2):
        moving = delta[:, axis] != 0
        enter, leave = np.full(len(indices), -np.inf), np.full(len(indices), np.inf)
        u = (low[axis] - start[moving, axis]) / delta[moving, axis]
        v = (high[axis] - start[moving, axis]) / delta[moving, axis]
        enter[moving], leave[moving] = np.minimum(u, v), np.maximum(u, v)
        t0, t1 = np.maximum(t0, enter), np.minimum(t1, leave)
    valid = t0 < t1
    first, last = start + delta * t0[:, None], start + delta * t1[:, None]
    # 完整端点直接复用，避免加减运算改变原坐标的浮点末位。
    first[t0 == 0], last[t1 == 1] = start[t0 == 0], end[t1 == 1]
    parts, current, previous = [], [], -2
    for index, left, right in zip(indices[valid], first[valid], last[valid]):
        left, right = left.tolist(), right.tolist()
        if current and index == previous + 1 and current[-1] == left:
            current.append(right)
        else:
            if current:
                parts.append(current)
            current = [left, right]
        previous = index
    if current:
        parts.append(current)
    return parts


def partition(source, destination, center, sizes):
    import ezdxf
    original = digest(source)
    destination.mkdir(parents=True, exist_ok=True)
    prepared = []
    for number, side in enumerate(sizes, 1):
        root = destination / f"{number:02d}_{side:g}m"
        root.mkdir()
        bounds = [[center[0] - side / 2, center[1] - side / 2],
                  [center[0] + side / 2, center[1] + side / 2]]
        native = root / "terrain-native-sources.jsonl"
        prepared.append({"root": root, "side_m": side, "bounds_xy": bounds,
                         "native_path": native, "writer": native.open("w", encoding="utf-8"),
                         "point_count": 0, "entity_count": 0, "gcd_count": 0, "contour_count": 0})
        prepared[-1]["writer"].write('{"kind":"header","schema_version":"1.0"}\n')
    watch = time.monotonic()
    for record in records(source):
        points = record["points"]
        for tile in prepared:
            low, high = tile["bounds_xy"]
            if record["kind"] == "point":
                point = points[0]
                parts = [points] if all(low[i] <= point[i] <= high[i] for i in range(2)) else []
            else:
                parts = clip_polyline(points, tile["bounds_xy"])
            for part in parts:
                row = {"kind": record["kind"], "layer": record["layer"], "points": part}
                tile["writer"].write(json.dumps(row, separators=(",", ":")) + "\n")
                tile["point_count"] += len(part)
                tile["entity_count"] += 1
                tile["gcd_count" if record["kind"] == "point" else "contour_count"] += 1
    output = []
    for tile in prepared:
        tile["writer"].write(json.dumps({"kind": "end", "point_count": tile["point_count"],
                                         "entity_count": tile["entity_count"]}) + "\n")
        tile["writer"].close()
        doc = ezdxf.new("R2013")
        doc.units = 6
        doc.appids.new("QX_TERRAIN_SOURCE")
        for layer in ("GCD", "SQX", "JQX"):
            doc.layers.new(layer, dxfattribs={"lineweight": 0})
        for index, row in enumerate(records(tile["native_path"])):
            attributes = {"layer": row["layer"], "lineweight": 0}
            points = row["points"]
            if row["kind"] == "point":
                entity = doc.modelspace().add_point(points[0], dxfattribs=attributes)
                entity.set_xdata("QX_TERRAIN_SOURCE", [(1000, "GCD_INSERT"), (1000, f"SPLIT_{index}")])
            else:
                closed = points[0] == points[-1]
                vertices = points[:-1] if closed else points
                if all(point[2] == vertices[0][2] for point in vertices):
                    attributes["elevation"] = vertices[0][2]
                    doc.modelspace().add_lwpolyline([point[:2] for point in vertices], close=closed, dxfattribs=attributes)
                else:
                    doc.modelspace().add_polyline3d(vertices, close=closed, dxfattribs=attributes)
        dxf = tile["root"] / "terrain-split.dxf"
        doc.saveas(dxf)
        item = {key: str(value) if isinstance(value, Path) else value for key, value in tile.items() if key != "writer"}
        item.update(source_path=str(source), source_sha256=original, native_sha256=digest(tile["native_path"]),
                    dxf_path=str(dxf), dxf_sha256=digest(dxf),
                    rule="RECTANGLE_CLIP_ORIGINAL_SEGMENTS_NO_DECIMATION")
        (tile["root"] / "split-report.json").write_text(json.dumps(item, ensure_ascii=False, indent=2), encoding="utf-8")
        output.append(item)
        print(f"SPLIT_READY {tile['side_m']:g}m {tile['point_count']}points {tile['contour_count']}curves", flush=True)
    assert digest(source) == original
    (destination / "split-manifest.json").write_text(json.dumps({"source_unchanged": True, "elapsed_seconds": time.monotonic()-watch,
        "center_xy": center, "parts": output}, ensure_ascii=False, indent=2), encoding="utf-8")


def gcd_only(destination):
    manifest_path = destination / "split-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for part in manifest["parts"]:
        path = Path(part["root"]) / "terrain-gcd-only.jsonl"
        count = 0
        with path.open("w", encoding="utf-8") as output:
            output.write('{"kind":"header","schema_version":"1.0"}\n')
            for row in records(part["native_path"]):
                if row["kind"] == "point":
                    output.write(json.dumps(row, separators=(",", ":")) + "\n")
                    count += 1
            output.write(json.dumps({"kind": "end", "point_count": count, "entity_count": count}) + "\n")
        assert count == part["gcd_count"]
        part.update(gcd_only_path=str(path), gcd_only_sha256=digest(path))
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("--stats", action="store_true")
    parser.add_argument("--gcd-only", action="store_true")
    parser.add_argument("--destination", type=Path)
    parser.add_argument("--center", type=float, nargs=2)
    parser.add_argument("--sizes", type=float, nargs="+", default=[100, 200, 400, 800, 1600, 3200, 6400])
    args = parser.parse_args()
    if args.gcd_only:
        gcd_only(args.destination)
    elif args.stats:
        print(json.dumps(statistics(args.source), ensure_ascii=False))
    else:
        partition(args.source, args.destination, args.center, args.sizes)
