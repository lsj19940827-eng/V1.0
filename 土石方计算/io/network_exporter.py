"""Export whole-route quantities and section drawings."""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import numpy as np
from .quantity_policy import quantity_title


FIELDS = ("excavation_volume", "backfill_volume", "embankment_volume", "total_fill_volume")
LABELS = ("天然开挖 m³", "结构周边回填 m³", "新增填筑 m³", "总填方 m³")
SECTION_NAMES = {"u_channel": "U形明渠", "rectangular_channel": "矩形明渠", "trapezoidal_channel": "梯形明渠",
                 "compound_trapezoidal_channel": "复式梯形明渠", "circular_channel": "圆形明渠",
                 "circular_culvert": "圆管涵", "rectangular_culvert": "矩形暗涵", "arch_culvert": "拱形暗涵",
                 "arch_tunnel": "圆拱直墙隧洞", "circular_tunnel": "圆形隧洞",
                 "flat_bottom_tunnel": "平底圆形隧洞", "horseshoe_tunnel": "马蹄形隧洞",
                 "aqueduct_u": "U形渡槽", "aqueduct_rectangular": "矩形渡槽",
                 "circular_siphon": "圆形埋管", "box_foundation": "闸基基坑"}
ROLES = {"excavation": ("天然开挖", (210, 65, 45, 255)),
         "backfill": ("结构周边回填", (230, 180, 40, 255)),
         "embankment": ("新增填筑", (65, 145, 210, 255)),
         "occupancy": ("结构及另列材料占位", (135, 135, 145, 255))}


def structure_label(payload, row):
    asset = next((a for a in payload.get("inputs", {}).get("network", {}).get("assets", [])
                  if a.get("asset_id") == row.get("asset_id")), row)
    if asset.get("kind") == "pressure_pipe": return "有压管道"
    if asset.get("kind") == "siphon": return "倒虹吸"
    if asset.get("section_type", row.get("section_type")) == "circular_channel":
        test = payload.get("test_only") or asset.get("test_only") or asset.get("is_test")
        return "圆形管渠（明流，测试埋设）" if test else "完整圆断面明流管渠"
    if asset.get("section_type") == "circular_culvert" and asset.get("source_type") == "明渠-圆形": return "圆管涵（明渠-圆形）"
    return SECTION_NAMES.get(row.get("section_type"), row.get("section_type", ""))


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _verify_sources(payload):
    for source in (payload.get("terrain", {}), payload.get("network_file", {})):
        expected = source.get("source_sha256", source.get("sha256"))
        if source.get("path") and expected and _sha(source["path"]) != expected:
            raise ValueError("源文件已变化，请重新计算后导出")


def export_network_result(payload, path, calculation=None):
    from app_渠系计算前端.runtime_platform import ensure_safe_windows_platform_queries
    ensure_safe_windows_platform_queries()
    if payload.get("method") == "exact_tin_actual_midpoint_section_integration":
        from .section_exporter import export_section_result
        return export_section_result(payload, path, calculation)
    if payload.get("status") != "READY" or not payload.get("converged"):
        raise ValueError("只能导出已完成并收敛的全线成果")
    _verify_sources(payload)
    path = Path(path).resolve()
    for original in (payload.get("terrain", {}).get("path"), payload.get("network_file", {}).get("path")):
        if original:
            same = path == Path(original).resolve()
            if not same and path.exists(): same = path.samefile(original)
            if same: raise ValueError("成果必须另存，不能覆盖源地形或全线输入及其链接")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix.lower() == ".json":
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    elif path.suffix.lower() == ".csv":
        from .workbench_drawings import layered_scope_note,layered_volume_columns
        layer_columns=layered_volume_columns(payload)
        fields=(*FIELDS,*(key for key,_ in layer_columns))
        labels=(*LABELS,*(name+" m³" for _,name in layer_columns))
        with path.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.writer(stream)
            writer.writerow([quantity_title("全线工程量", payload), *labels])
            writer.writerow(["去重合计", *(payload.get(k) for k in fields)])
            writer.writerow([])
            writer.writerow(["对象编号", "名称", "类型", "起桩 m", "止桩 m", "真长 m", *labels])
            for row in payload.get("rows", payload.get("assets", [])):
                writer.writerow([row.get("asset_id"), row.get("name"), structure_label(payload, row),
                                 row.get("station_start"), row.get("station_end"),
                                 row.get("length", row.get("station_end", 0)-row.get("station_start", 0)),
                                 *(row.get(k) for k in fields)])
            writer.writerow([])
            writer.writerow(["共用范围归属", payload.get("allocation_policy", "")])
            writer.writerow(["输入摘要", payload.get("input_hash", "")])
            writer.writerow(["地形摘要", payload.get("terrain", {}).get("source_sha256", "")])
            note=layered_scope_note(payload)
            if note:writer.writerow(["简化分层及计量范围",note])
    elif path.suffix.lower() == ".dxf":
        if calculation is None:
            raise ValueError("保存实体剖面须使用本次实际计算实体")
        return _sections(payload, path, calculation)
    else:
        raise ValueError("全线成果请选择 CSV、JSON 或 DXF")
    return str(path)


def _sections(payload, path, calculation):
    import ezdxf
    from ezdxf import bbox
    import shutil
    import tempfile
    from ..services.network_alignment import NetworkAlignment
    alignment = NetworkAlignment.from_dict(payload["inputs"]["network"]["alignment"])
    document = ezdxf.new("R2013"); document.units = 6
    document.appids.new("QX_NETWORK_SECTION")
    for role, (label, color) in ROLES.items():
        document.layers.new(role, dxfattribs={"color": {"excavation": 1, "backfill": 30, "embankment": 5, "occupancy": 8}[role]})
    model = document.modelspace()
    shift = np.asarray(calculation.origin)
    records, views = [], []
    text_height, text_gap, column_gap, row_gap = 2.5, 5.0, 20.0, 20.0
    for i, asset in enumerate(payload.get("rows", payload.get("assets", []))):
        station = (asset["station_start"]+asset["station_end"])/2
        xy = np.asarray(alignment.get_xy_at_station(station))-shift[:2]
        angle = alignment.get_tangent_angle_at_station(station)
        t = np.array([np.cos(angle), np.sin(angle)]); lateral = np.array([t[1], -t[0]])
        matrix = np.array([[*lateral, 0, -float(lateral@xy)], [0, 0, 1, shift[2]],
                           [*t, 0, -float(t@xy)]])
        paths = []
        for role in ROLES:
            solid = calculation.solids.get(role)
            if solid is None or solid.is_empty(): continue
            section = solid.transform(matrix).slice(0)
            for polygon in section.to_polygons():
                if len(polygon) >= 3:
                    values = np.asarray(polygon, dtype=float)
                    if values.ndim != 2 or values.shape[1] != 2 or not np.isfinite(values).all():
                        raise ValueError("实际实体剖面含无效坐标")
                    paths.append((role, values))
        if not paths: continue
        left = min(p[:, 0].min() for _, p in paths)
        right = max(p[:, 0].max() for _, p in paths)
        bottom = min(p[:, 1].min() for _, p in paths)
        top = max(p[:, 1].max() for _, p in paths)
        title = quantity_title(f"{asset['asset_id']} S={station:.3f} Z0={bottom:.3f}", payload)
        title_entity = model.add_text(title, dxfattribs={"height": text_height, "insert": (0, 0)})
        title_box = bbox.extents([title_entity])
        text_left = float(title_box.extmin.x) if title_box.has_data else 0.0
        text_width = max(float(title_box.size.x) if title_box.has_data else 0.0,
                         len(title)*text_height*1.2)
        text_bottom = min(float(title_box.extmin.y) if title_box.has_data else 0.0, -text_height*.5)
        text_top = max(float(title_box.extmax.y) if title_box.has_data else text_height, text_height*1.2)
        views.append({"asset": asset, "station": station, "paths": paths, "left": float(left),
                      "bottom": float(bottom), "right": float(right), "top": float(top),
                      "title": title_entity, "text_left": text_left, "text_bottom": text_bottom,
                      "text_top": text_top, "width": max(float(right-left), text_width),
                      "height": float(top-bottom)+text_gap+text_top-text_bottom})
    widths = [max((v["width"] for j, v in enumerate(views) if j%4 == col), default=0.) for col in range(4)]
    xstarts = [0.]
    for width in widths[:-1]:
        xstarts.append(xstarts[-1]+width+column_gap)
    row_heights = [max(v["height"] for v in views[j:j+4]) for j in range(0, len(views), 4)]
    row_tops = [0.]
    for height in row_heights[:-1]:
        row_tops.append(row_tops[-1]-height-row_gap)
    for index, view in enumerate(views):
        col, row = index%4, index//4
        x, top = xstarts[col], row_tops[row]
        bottom = top-(view["top"]-view["bottom"])
        title_y = bottom-text_gap-view["text_top"]
        view_id = f"section-{index:05d}"
        tags = [(1000, view_id), (1040, view["station"])]
        for role, polygon in view["paths"]:
            entity = model.add_lwpolyline([(float(px-view["left"]+x), float(z-view["bottom"]+bottom))
                                          for px, z in polygon], close=True, dxfattribs={"layer": role})
            entity.set_xdata("QX_NETWORK_SECTION", tags)
        view["title"].dxf.insert = (x-view["text_left"], title_y)
        view["title"].set_xdata("QX_NETWORK_SECTION", tags)
        records.append({"asset_id": view["asset"]["asset_id"], "station": view["station"],
                        "polygon_count": len(view["paths"]), "view_id": view_id, "layout_column": col,
                        "layout_row": row, "source_section_bounds": [view["left"], view["bottom"], view["right"], view["top"]],
                        "layout_envelope": [x, title_y+view["text_bottom"], x+view["width"], top]})
    with tempfile.TemporaryDirectory(prefix=".network-sections-", dir=path.parent) as temporary:
        temporary = Path(temporary)
        staged, audit = temporary/"sections.dxf", temporary/"sections.audit.json"
        document.saveas(staged)
        saved = ezdxf.readfile(staged)
        if saved.audit().errors:
            raise ValueError("保存后DXF审计失败")
        groups = {}
        for entity in saved.modelspace():
            if entity.has_xdata("QX_NETWORK_SECTION"):
                key = entity.get_xdata("QX_NETWORK_SECTION")[0].value
                groups.setdefault(key, []).append(entity)
        if len(groups) != len(records):
            raise ValueError("保存后DXF剖面分组数量改变")
        envelopes = []
        for record in records:
            actual = bbox.extents(groups[record["view_id"]])
            if not actual.has_data:
                raise ValueError("保存后DXF剖面没有有效布局包络")
            record["saved_geometry_envelope"] = [float(actual.extmin.x), float(actual.extmin.y),
                                                 float(actual.extmax.x), float(actual.extmax.y)]
            planned = record["layout_envelope"]
            envelopes.append([min(planned[0], actual.extmin.x), min(planned[1], actual.extmin.y),
                              max(planned[2], actual.extmax.x), max(planned[3], actual.extmax.y)])
        for first in range(len(envelopes)):
            for second in range(first+1, len(envelopes)):
                a, b = envelopes[first], envelopes[second]
                if min(a[2], b[2])-max(a[0], b[0]) > 1e-8 and min(a[3], b[3])-max(a[1], b[1]) > 1e-8:
                    raise ValueError(f"保存后DXF剖面布局重叠：{records[first]['asset_id']} / {records[second]['asset_id']}")
        report = {"path": str(path), "sha256": _sha(staged), "saved_reopened": True, "audit_errors": 0,
                  "input_hash": payload["input_hash"], "sections": records,
                  "layout": {"columns": 4, "column_gap": column_gap, "row_gap": row_gap, "text_gap": text_gap,
                             "saved_envelopes": envelopes, "saved_no_overlap": True}}
        audit.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        _verify_sources(payload)
        previous = temporary/"previous.dxf"
        existed = path.exists()
        if existed:
            shutil.copy2(path, previous)
        committed = False
        try:
            staged.replace(path)
            committed = True
            audit.replace(path.with_suffix(".dxf.audit.json"))
        except BaseException:
            if committed:
                if existed:
                    previous.replace(path)
                else:
                    path.unlink(missing_ok=True)
            raise
    return str(path)
