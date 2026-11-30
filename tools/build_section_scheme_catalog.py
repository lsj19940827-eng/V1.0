"""Compile reviewed source sections and preserve original DXF vectors in SVG.

The source files are read only. Crop windows and title handles were checked
against the active source drawings; no CAD-coordinate measurements become
engineering dimensions. Run with --render to regenerate the vector previews.
"""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
RESOURCE = ROOT / "土石方计算/resources/engineering_drawings"
OUTPUT = ROOT / "outputs/section_scheme_catalog_20261018"
REVISION = "2026-10-18.1"
UNCOUNTED = ["钢筋", "止水", "排水", "支护", "膜搭接损耗"]

# x/y bounds are only view windows in the drawing coordinate system.
# They are deliberately not divided by drawing scale to invent dimensions.
CROPS = {
    "mp_cut": ("mp", "Model", [3430, 130, 3810, 306], "67CF"),
    "mp_mixed": ("mp", "Model", [3410, -47, 3820, 125], "6825"),
    "mp_fill": ("mp", "Model", [3410, -230, 3840, -47], "6886"),
    "left_limestone_cut": ("left", "Model", [2470, 1845, 2800, 2010], "5F9"),
    "left_limestone_wall": ("left", "Model", [2490, 1600, 2820, 1755], "7E0"),
    "left_clay_cut": ("left", "Model", [2800, 1858, 3270, 2010], "AFE"),
    "left_clay_mixed": ("left", "Model", [3315, 1770, 3760, 1995], "C9B"),
    "left_clay_fill": ("left", "Model", [3290, 1585, 3780, 1760], "1874"),
    "shihe_box": ("culvert", "Model", [457730, 3040590, 458095, 3040790], "8BE8C"),
    "shihe_rebar_section": ("culvert", "Model", [458370, 3040590, 458585, 3040770], "8C474"),
    "tzk_rect_a": ("tzk", "Model", [120, 2760, 590, 2960], "D5BE"),
    "tzk_rect_b": ("tzk", "Model", [120, 2515, 610, 2730], "DB0C"),
    "tzk_rect_c": ("tzk", "Model", [950, 2740, 1390, 2990], "E044"),
    "tzk_rect_d": ("tzk", "Model", [965, 2490, 1385, 2720], "E359"),
    "tzk_rect_e": ("tzk", "Model", [1400, 2745, 1745, 2980], "E35E"),
    "tzk_tunnel_iii": ("tzk", "Model", [160, 2167, 375, 2400], "F536"),
    "tzk_tunnel_iv": ("tzk", "Model", [160, 1890, 390, 2135], "F537"),
    "tzk_tunnel_v": ("tzk", "Model", [550, 2160, 775, 2400], "F5BA"),
    "tzk_box_road": ("tzk", "Model", [140, 1574, 500, 1810], "11E7C"),
    "tzk_box_general": ("tzk", "Model", [530, 1560, 925, 1810], "1C9BE"),
    "tzk_arch_box": ("tzk", "Model", [145, 1290, 510, 1572], "126B9"),
    "tzk_pipe_a": ("tzk", "Model", [970, 1635, 1340, 1820], "12B11"),
    "tzk_pipe_b": ("tzk", "Model", [970, 1472, 1375, 1635], "1E605"),
    "tzk_pipe_c": ("tzk", "Model", [970, 1285, 1375, 1472], "1E66D"),
    "tzk_pipe_d": ("tzk", "Model", [1375, 1640, 1730, 1810], "1E5FF"),
    "tzk_pipe_e": ("tzk", "Model", [1385, 1470, 1770, 1635], "1E602"),
    "tzk_pipe_f": ("tzk", "Model", [1810, 1635, 2220, 1820], "1E67A"),
    "tzk_pipe_g": ("tzk", "Model", [1810, 1440, 2220, 1635], "1E67E"),
    "tzk_pipe_paddy": ("tzk", "Model", [1410, 1312, 1690, 1467], "1F5FA"),
    "tzk_box_paddy": ("tzk", "Model", [1850, 1248, 2220, 1440], "1F9EB"),
    "tzk_aqueduct_u": ("tzk", "Model", [150, 300, 535, 605], "C141"),
    "tzk_aqueduct_rect": ("tzk", "Model", [160, 85, 420, 300], "1CFF1"),
    "tzk_siphon_a": ("tzk", "Model", [140, -175, 530, 30], "1D10E"),
    "tzk_siphon_b": ("tzk", "Model", [140, -365, 530, -180], "19F28"),
    "tzk_siphon_c": ("tzk", "Model", [140, -540, 515, -365], "1A51E"),
    "tzk_siphon_d": ("tzk", "Model", [540, -180, 925, 35], "1ABC6"),
    "tzk_siphon_e": ("tzk", "Model", [540, -390, 925, -180], "1B290"),
    "tzk_bridge_a": ("tzk", "Model", [970, -205, 1355, 35], "1BB0E"),
    "tzk_bridge_b": ("tzk", "Model", [970, -465, 1355, -210], "1BB3E"),
    "tzk_bridge_c": ("tzk", "Model", [1360, -195, 1745, 35], "1BBF0"),
    "tzk_slope_a": ("tzk", "Model", [135, 980, 530, 1215], "18D74"),
    "tzk_slope_b": ("tzk", "Model", [135, 720, 530, 980], "18C46"),
    "tzk_slope_c": ("tzk", "Model", [540, 1010, 930, 1215], "18C87"),
    "tzk_slope_d": ("tzk", "Model", [540, 725, 930, 1010], "18F3B"),
}


def _read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def validate_crop_windows(crops=None):
    """Fail before generation if two single-section windows share drawing area."""
    items = list((CROPS if crops is None else crops).items())
    for index, (key, (drawing, layout_name, bounds, _)) in enumerate(items):
        if len(bounds) != 4 or bounds[0] >= bounds[2] or bounds[1] >= bounds[3]:
            raise ValueError("Invalid section preview bounds: " + key)
        for other, (did, layout, window, _) in items[index + 1:]:
            if (drawing == did and layout_name == layout
                    and max(bounds[0], window[0]) < min(bounds[2], window[2])
                    and max(bounds[1], window[1]) < min(bounds[3], window[3])):
                raise ValueError("Overlapping section previews: " + key + " / " + other)


def _preview_entity_allowed(drawing_id, entity):
    if entity.dxftype() == "VIEWPORT" or entity.dxf.layer in {"图框", "图签"}:
        return False
    handle = entity.dxf.handle
    if drawing_id == "tzk" and handle in {"1C05B", "1C146"}:
        return False  # Whole-sheet notes are not an individual section.
    if drawing_id == "mp" and (handle == "6E78" or 0xA1FE <= int(handle, 16) <= 0xA213):
        return False  # Adjacent joint-detail inset and its notes frame.
    return True


def validate_preview_annotations(crop_id, bounds, annotations):
    """A clipped glyph or dimension is a generation error, not a valid preview.

    Use rendered-font extents in drawing coordinates, before SVG clipping hides
    the evidence. Terrain and other intentionally extended lines may be clipped.
    ``annotations`` contains (handle, (xmin, ymin, xmax, ymax)) pairs.
    """
    tolerance = 1e-6
    for handle, box in annotations:
        intersects = (max(bounds[0], box[0]) < min(bounds[2], box[2])
                      and max(bounds[1], box[1]) < min(bounds[3], box[3]))
        contained = all((box[0] >= bounds[0] - tolerance, box[1] >= bounds[1] - tolerance,
                         box[2] <= bounds[2] + tolerance, box[3] <= bounds[3] + tolerance))
        if intersects and not contained:
            raise ValueError("Clipped section annotation: " + crop_id + " / " + handle)


def _source(crop_id, evidence):
    drawing_id, layout_name, bounds, title_handle = CROPS[crop_id]
    e = evidence[drawing_id]
    selected = [t for t in e["texts"] if t.get("layout") == layout_name
                and len(t.get("position", [])) >= 2
                and bounds[0] <= t["position"][0] <= bounds[2]
                and bounds[1] <= t["position"][1] <= bounds[3]]
    title = next((t for t in e["texts"] if t.get("handle") == title_handle), None)
    if title is None:
        raise ValueError("Missing verified original section title: " + crop_id)
    return {"drawing_id": drawing_id, "source_sha256": e["source_sha256"],
            "source_layout": layout_name, "source_bounds": bounds,
            "source_preview": "section_previews/" + crop_id + ".svg",
            "source_handles": list(dict.fromkeys([title_handle] + [t["handle"] for t in selected])),
            "source_title": title["text"], "source_title_handle": title_handle,
            "source_texts": [{"handle": t["handle"], "text": t["text"],
                              "position": t["position"]} for t in selected]}


def _concrete(thickness=None, grade="C25W6F50", closed=False):
    fields = {"section.material": "concrete", "section.material_grade": grade,
              "section.material_specs.concrete": {"name": "主体混凝土", "material": "concrete", "grade": grade}}
    if thickness is not None:
        fields.update({"section." + key: thickness for key in
                       ("base_thickness", "wall_thickness_left", "wall_thickness_right")})
        if closed:
            fields["section.roof_thickness"] = thickness
    return fields


def _numeric_table_rows(table, y_range, columns):
    """Compile explicit table values, retaining each value's original handle."""
    cells = [x for x in table["cells"] if y_range[0] <= x["position"][1] <= y_range[1]]
    row_ys = sorted({round(x["position"][1], 0) for x in cells}, reverse=True)
    rows = []
    for y in row_ys:
        group = [x for x in cells if abs(x["position"][1]-y) < .55]
        values, handles = {}, []
        for name, x_center in columns.items():
            candidates = [x for x in group if abs(x["position"][0]-x_center) < 4]
            if len(candidates) != 1:
                break
            cell = candidates[0]
            try:
                values[name] = float(cell["text"].strip())
            except ValueError:
                break
            handles.append(cell["handle"])
        else:
            rows.append({**values, "source_handles": handles})
    if not rows:
        raise ValueError("Source table has no unambiguous numeric rows")
    return rows


def _pipe_schedule(rows, letter, *, table, section_types, asset_kinds, siphon=False):
    output = []
    seen = set()
    for row in rows:
        d = row["D"]
        if d in seen:
            continue
        seen.add(d)
        fields = {"construction.working_space_left": row["b"], "construction.working_space_right": row["b"]}
        sand = letter == ("a" if siphon else "b")
        encased = letter == "d" or (letter == "e" and not siphon)
        if encased:
            fields.update({"construction.encasement." + k: row["b1"] for k in
                           ("side_thickness", "bottom_thickness", "top_thickness")})
        else:
            fields["construction.pipe_seat.base_thickness"] = row["t1"] if sand else row["t2"]
            fields["construction.pipe_seat.bottom_width_mode"] = "trench_bottom" if sand else "support_chord_plus_sides"
            if not sand:
                fields["construction.pipe_seat.extension"] = row["B"]
        output.append({"match_value": d, "fields": fields, "source_handles": row["source_handles"]})
    return {"match_field": "section.inner_diameter", "selection": "exact",
            "section_types": section_types, "asset_kinds": asset_kinds,
            "source_table": table, "source_units": "m", "out_of_range": "requires_explicit_parameters",
            "rows": output}


def compile_catalog():
    validate_crop_windows()
    drawing_ids = {crop[0] for crop in CROPS.values()}
    drawings = [drawing for drawing in _read(RESOURCE / "catalog.json")["drawings"]
                if drawing["drawing_id"] in drawing_ids]
    evidence = {x["drawing_id"]: _read(RESOURCE / x["evidence_files"][0]) for x in drawings}
    templates = {x["template_id"]: x for x in _read(RESOURCE / "templates.json")["templates"]}
    sources = {key: _source(key, evidence) for key in CROPS}
    schemes = []

    def add(key, title, group, types, condition, description, *, fields=None, required=(),
            status=None, source=None, notes=(), constraints=None, **extra):
        s = {"scheme_id": key, "version": REVISION, "title": title,
             "structure_group": group, "section_types": types, "condition": condition,
             "description": description, **deepcopy(sources[source or key]),
             "fields": deepcopy(fields or {}), "required_fields": list(required),
             "constraints": {"terrain_mode": "not_applicable", "special_environment": condition,
                             "required_fields": list(required), **(constraints or {})},
             "applicability_notes": list(notes), "terrain_variants": {},
             "calculation_status": status or ("requires_parameters" if required else "ready"),
             "uncounted_items": list(UNCOUNTED), "source_units": "原图局部特注优先；其余尺寸cm，特性表m",
             "net_dimension_policy": "follow_waterline_with_explicit_user_overrides",
             **extra}
        # Full source texts remain in per-section evidence, not the user-facing UI.
        s.pop("source_texts")
        if key.startswith("tzk_aqueduct_"):
            s["source_review_required"] = "原渡槽图幅有贯穿整图的交叉标记（1FC60、1FC61），含义未注明，须核实图幅有效性。"
            s["source_handles"] += ["1FC60", "1FC61"]
        schemes.append(s)
        return s

    def variant(crop, code, fields, **extra):
        source = deepcopy(sources[crop]); source.pop("source_texts")
        return {**source, "condition": code, "label": {"cut": "全挖", "mixed": "半挖半填", "fill": "全填"}[code],
                "fields": deepcopy(fields), "required_fields": [], **extra}

    # One U family. No selectable all-cut / half-cut / fill schemes.
    base = deepcopy(templates["mp_u_lining"]["fields"])
    base["section.component_specs"] = []
    mp = add("mp_u_family", "U形衬砌与复合防渗", "U形明渠", ["u_channel"], "general",
             "8cm C25W6F100衬砌；填挖按当前桩号地形自动判别。\n来源：马鹏支渠；净尺寸随水面线。",
             fields=base, source="mp_cut", constraints={"terrain_mode": "automatic"},
             notes=["全填原图标注土工膜，总说明第7条仅列全挖与半挖半填；全填防渗层须明确核定。",
                    "砂浆找平仅用于置于填筑体的膜下部，不能把全挖原岩一律加2cm砂浆。"])
    cut_fields = deepcopy(templates["mp_u_cut"]["fields"])
    cut_fields["section.component_specs"] = [c for c in cut_fields["section.component_specs"] if c["material"] == "geomembrane"]
    mixed_fields = deepcopy(templates["mp_u_half_fill"]["fields"])
    mixed_fields["section.component_specs"][0]["placement_condition"] = "on_fill_contact_only"
    fill_fields = deepcopy(templates["mp_u_fill"]["fields"])
    fill_fields["section.component_specs"] = []
    mp["terrain_variants"] = {
        "cut": variant("mp_cut", "cut", cut_fields),
        "mixed": variant("mp_mixed", "mixed", mixed_fields,
                         unresolved_conditions=["2cm砂浆仅计填筑接触面，须使用实际填筑接触范围。"]),
        "fill": variant("mp_fill", "fill", fill_fields, required_fields=["section.fill_membrane_confirmed", "section.fill_membrane_mode"],
                        field_choices={"section.fill_membrane_mode": {
                            "with_membrane": {"label": "经核定设复合膜及填筑接触面砂浆", "fields": {"section.component_specs": deepcopy(mixed_fields["section.component_specs"])}},
                            "without_membrane": {"label": "经核定不设防渗层", "fields": {"section.component_specs": []}}}},
                        unresolved_conditions=["图中标土工膜而总说明未列全填；未核定前不能将防渗层计零。"],
                        calculation_status="requires_parameters")}
    mp["reference_dimensions"] = deepcopy(templates["mp_u_lining"].get("reference_dimensions", {}))

    # Geology / retaining-wall choice is a construction choice, terrain case is automatic.
    clay = add("left_clay_family", "梯形衬砌与防渗（黏土岩）", "梯形明渠", ["trapezoidal_channel"], "clay_rock",
               "10cm C25W6F100衬砌与0.5mm复合膜；填挖自动判别。\n来源：左干渠，填筑接触面设M10找平。",
               fields=templates["left_cut"]["fields"], source="left_clay_cut",
               constraints={"terrain_mode": "automatic", "geology": "黏土岩无/弱膨胀"})
    clay["terrain_variants"] = {code: variant("left_clay_" + code, code, templates[tid]["fields"])
                               for code, tid in [("cut", "left_cut"), ("mixed", "left_half_fill"), ("fill", "left_fill")]}
    for v in clay["terrain_variants"].values():
        for component in v["fields"].get("section.component_specs", []):
            if component["material"] == "mortar":
                component["placement_condition"] = "on_fill_contact_only"
    limestone_fields = _concrete(.1, "C25W6F100")
    limestone_fields["section.component_specs"] = deepcopy(templates["left_cut"]["fields"]["section.component_specs"])
    limestone_fields.update({"construction.excavation_slope_left": .75, "construction.excavation_slope_right": .75})
    add("left_limestone_family", "梯形衬砌与防渗（灰岩）", "梯形明渠", ["trapezoidal_channel"], "limestone",
        "灰岩基础衬砌与复合膜；地形自动判别填挖。\n来源：左干渠；原图仅核定该族全挖断面。",
        fields=limestone_fields, source="left_limestone_cut", constraints={"terrain_mode": "automatic", "geology": "灰岩"},
        terrain_variants={"cut": variant("left_limestone_cut", "cut", limestone_fields)})
    add("left_limestone_retaining", "梯形渠与浆砌石挡墙（灰岩）", "梯形明渠", ["trapezoidal_channel"], "retaining_wall",
        "灰岩基础、浆砌石挡墙及渠身衬砌。\n来源：左干渠；挡墙基础按实测地质确定。",
        fields=_concrete(.1, "C25W6F100"), source="left_limestone_wall",
        required=["section.retaining_wall_profile"],
        constraints={"terrain_mode": "automatic", "geology": "灰岩"},
        notes=["挡墙为断面主体占位，不能按普通梯形衬砌替代；墙体实际轮廓待输入。"])

    # The five rectangular typicals are structural alternatives, not terrain labels.
    for letter, desc in [("a", "矩形渠身与管理侧道路"), ("b", "矩形渠身与两侧边坡支护"),
                         ("c", "矩形渠身与高边坡平台"), ("d", "矩形渠身与C20混凝土回填"),
                         ("e", "矩形渠身与C20基础换填")]:
        req = ["section.base_thickness", "section.wall_thickness_left", "section.wall_thickness_right"]
        if letter in {"d", "e"}:
            req.append("section.foundation_replacement_profile")
        add("tzk_rect_" + letter, "矩形明渠" + letter.upper() + "型 · " + desc, "矩形明渠", ["rectangular_channel"], "general",
            desc + "；填挖按地形自动判别。\n来源：亭子口，厚度按原表及当前设计核对。",
            fields=_concrete(grade="C25W6F100" if letter == "a" else "C25W6F50"), required=req,
            constraints={"terrain_mode": "automatic"}, reference_tables=["矩形明渠典型断面特性表"])
    for roman, grade, thick in [("iii", "Ⅲ", .3), ("iv", "Ⅳ", .4), ("v", "Ⅴ", .5)]:
        fields = _concrete(thick, "C25W6F100", True)
        fields["section.lining_thickness"] = thick
        fields["section.shotcrete_thickness"] = 0.
        if roman == "v":
            fields["construction.bedding_thickness"] = .1
            fields["construction.bedding_extension"] = 0.
            fields["construction.bedding_reference"] = "lining_outer_bottom"
            fields["section.material_specs.bedding"] = {"name": "C25F50混凝土垫层", "material": "concrete", "grade": "C25F50"}
        add("tzk_tunnel_" + roman, grade + "类围岩城门洞隧洞", "隧洞", ["arch_tunnel"], "rock_" + roman,
            f"城门洞隧洞，{int(thick * 100)}cm C25W6F100衬砌。\n来源：亭子口；锚杆、钢拱架等支护数量本轮未计。",
            fields=fields, reference_tables=["隧洞典型断面特性表"],
            notes=["本典型横断面未画喷混凝土层；支护、灌浆和排水独立数量本轮未计。"])
    for key, title, condition in [("tzk_box_general", "矩形暗涵 · 一般埋设", "general"),
                                  ("tzk_box_road", "矩形暗涵 · 道路恢复", "road"),
                                  ("tzk_box_paddy", "矩形暗涵 · 跨水田", "paddy")]:
        fields = _concrete(.4, "C25W6F50", True)
        req = []
        if condition == "paddy":
            fields.update({"construction.excavation_slope_left": 0., "construction.excavation_slope_right": 0.})
            # 1FA7E and 1FA96 dimension each side from the outside wall to the sheet pile in centimetres.
            fields.update({"construction.working_space_left": .5, "construction.working_space_right": .5})
            fields.update({"construction.foundation_replacement_thickness": .6, "construction.foundation_replacement_material": "rockfill"})
            req = ["construction.foundation_replacement_width", "construction.foundation_replacement.side_slope"]
        box_scheme = add(key, title, "矩形暗涵", ["rectangular_culvert"], condition,
            "40cm主体混凝土；" + ("水田直挖及石渣换填。" if condition == "paddy" else "按当前地形形成开挖与回填。")
            + "\n来源：亭子口，附属钢筋、止水、支护未计。", fields=fields, required=req,
            reference_tables=["矩形暗涵典型断面特性表"])
        if condition == "paddy":
            box_scheme["source_design_notes"] = ["两侧工作面从涵身外壁量至钢板桩，各 50 cm（原图 1FA7E、1FA96）。"]
            box_scheme["version"] = "2026-11-21.1"
    add("tzk_arch_box", "城门洞暗涵 · 隧洞进出口延长", "城门洞暗涵", ["arch_culvert"], "portal_extension",
        "40cm C25W6F100衬砌，适用于隧洞进出口延长段。\n来源：亭子口；净尺寸随当前水面线。",
        fields=_concrete(.4, "C25W6F100", True), reference_tables=["城门洞暗涵典型断面特性表"])
    add("shihe_box", "箱涵 · 四角倒角与C15找平", "矩形暗涵", ["rectangular_culvert"], "general",
        "30cm主体、30cm内倒角，10cm C15找平。\n来源：石河分干渠；钢筋及止水本轮未计。",
        fields=templates["shihe_box"]["fields"], auxiliary_previews=[sources["shihe_rebar_section"]["source_preview"]])

    # Shared pressure/circular-pipe alternatives retain exact per-diameter schedules.
    pipe_types = ["circular_channel", "circular_culvert", "circular_siphon"]
    pipe_conditions = {"a": ("一般陡坡 · 120°混凝土管座", "steep"),
                       "b": ("一般缓坡 · 120°砂垫层", "general"),
                       "c": ("软基 · 管座及石渣换填", "soft_ground"),
                       "d": ("跨道路铁路 · 混凝土包封", "road"),
                       "e": ("转弯段 · 混凝土包封", "bend"),
                       "f": ("边坡段F型 · 混凝土管座", "hillside_f"),
                       "g": ("边坡段G型 · 混凝土管座", "hillside_g"),
                       "paddy": ("跨水田 · 管座及石渣换填", "paddy")}
    for letter, (title, condition) in pipe_conditions.items():
        fields = {}
        req = ["section.outer_diameter", "construction.working_space_left", "construction.working_space_right"]
        if letter in {"d", "e"}:
            fields["construction.encasement.enabled"] = True
            req += ["construction.encasement.side_thickness", "construction.encasement.bottom_thickness", "construction.encasement.top_thickness"]
            fields.update({"construction.encasement.separate_material": True, "construction.encasement.material": "concrete",
                           "construction.encasement.grade": "C25F50", "construction.encasement.name": "C25F50混凝土包管"})
        else:
            fields.update({"construction.pipe_seat.enabled": True, "construction.pipe_seat.support_angle": 120.,
                           "construction.pipe_seat.material_role": "bedding" if letter == "b" else "concrete",
                           "construction.pipe_seat.bottom_width_mode": "trench_bottom" if letter == "b" else "support_chord_plus_sides"})
            req += ["construction.pipe_seat.base_thickness"]
            if letter != "b":
                req.append("construction.pipe_seat.extension")
            role = "bedding" if letter == "b" else "concrete"
            fields.update({"construction.pipe_seat.separate_material": letter != "b",
                           "construction.pipe_seat.material": "sand" if letter == "b" else "concrete",
                           "construction.pipe_seat.grade": "" if letter == "b" else "C20F50",
                           "construction.pipe_seat.name": "砂垫层" if letter == "b" else "C20F50混凝土管座"})
            if letter == "b":
                fields["section.material_specs.bedding"] = {"name": "砂垫层", "material": "sand", "grade": ""}
        if letter in {"c", "paddy"}:
            fields["construction.foundation_replacement_thickness"] = .6
            fields["construction.foundation_replacement_material"] = "rockfill"
            req.append("construction.foundation_replacement_width")
            req.append("construction.foundation_replacement.side_slope")
        if letter == "paddy":
            fields.update({"construction.excavation_slope_left": 0., "construction.excavation_slope_right": 0.})
        add("tzk_pipe_" + letter, title, "圆管涵与有压管道", pipe_types, condition,
            title + "；管材与外径按实际设计。\n来源：亭子口，净管径随水面线，基座参数按原表核对。",
            fields=fields, required=req, reference_tables=["圆管涵特性表", "压力管道特性表"],
            source_design_notes=["基座底宽=√3×(D/2+t)+2B；B、t2、b、b1按相应原表。",
                                 "原图参数表不应跨管材推导施工外径，PCCP需实际分层。"])

    for kind, title in [("u", "U形渡槽槽身"), ("rect", "矩形渡槽槽身")]:
        add("tzk_aqueduct_" + kind, title, "渡槽", ["aqueduct_u" if kind == "u" else "aqueduct_rectangular"], "general",
            "C30F100W6槽身，净尺寸随水面线。\n来源：亭子口；槽身厚度及离散基础需对应当前设计。",
            fields=_concrete(grade="C30F100W6"),
            required=["section.base_thickness", "section.wall_thickness_left", "section.wall_thickness_right"],
            reference_tables=["U型渡槽特性表" if kind == "u" else "矩形渡槽特性表"],
            notes=["原图为槽身横剖；墩台、桩基需实际位置和实体尺寸，未提供不能计为零。"])

    for letter, title, condition in [("a", "一般埋管砂垫层", "general"), ("b", "斜坡≥16°混凝土基座", "steep"),
                                     ("c", "跨冲沟基座与格宾石笼", "gully"), ("d", "跨公路包封", "road"),
                                     ("e", "跨覆盖层混凝土基座", "overburden")]:
        fields = {}
        req = ["section.outer_diameter", "construction.working_space_left", "construction.working_space_right"]
        if letter == "d":
            fields["construction.encasement.enabled"] = True
            fields.update({"construction.encasement.separate_material": True, "construction.encasement.material": "concrete",
                           "construction.encasement.grade": "C25F50", "construction.encasement.name": "C25F50混凝土包管"})
            req += ["construction.encasement.side_thickness", "construction.encasement.bottom_thickness", "construction.encasement.top_thickness"]
        else:
            fields.update({"construction.pipe_seat.enabled": True, "construction.pipe_seat.support_angle": 120.,
                           "construction.pipe_seat.material_role": "bedding" if letter == "a" else "concrete",
                           "construction.pipe_seat.bottom_width_mode": "trench_bottom" if letter == "a" else "support_chord_plus_sides",
                           "construction.pipe_seat.separate_material": letter != "a",
                           "construction.pipe_seat.material": "sand" if letter == "a" else "concrete",
                           "construction.pipe_seat.grade": "" if letter == "a" else "C25F50",
                           "construction.pipe_seat.name": "砂垫层" if letter == "a" else "C25F50混凝土基座"})
            req += ["construction.pipe_seat.base_thickness"]
            if letter != "a":
                req.append("construction.pipe_seat.extension")
        if letter == "c":
            req += ["section.gabion_profile"]
        siphon_scheme = add("tzk_siphon_" + letter, "倒虹管" + letter.upper() + "型 · " + title, "倒虹管", ["circular_siphon"], condition,
            title + "，按实际管材外径和基础条件使用。\n来源：亭子口；原表按不同管径给出基座构造。",
            fields=fields, required=req, reference_tables=["倒虹管特性表"])
        if letter == "c":
            siphon_scheme["source_review_required"] = "原C型管座底宽公式标注√3(D+2t)，与120°管座及其它典型图的√3(D/2+t)不一致；须核定当前设计管座几何。"
            siphon_scheme["source_conflicts"] = [{"source_handle": "88F9", "text": "√3(D+2t)", "conflict": "120°管座支承弦宽为√3(D/2+t)，原式不能直接套用。"}]
    for letter in "abc":
        add("tzk_bridge_" + letter, "管桥" + letter.upper() + "型", "管桥", ["circular_siphon"], "pipe_bridge",
            "架空倒虹管与梁、承台或基础组合。\n来源：亭子口，梁与墩台需实际实体尺寸和布置。",
            fields={"construction.installation_mode": "elevated", "construction.pipe_seat.enabled": False,
                    "construction.encasement.enabled": False, "construction.bedding_thickness": 0.}, required=["section.discrete_components"],
            notes=["源图说明明确未标注详细尺寸详见后续设计；不得按连续埋管开挖。"],
            constraints={"requires_dedicated_bridge_geometry": True})
    for letter in "abcd":
        add("tzk_slope_" + letter, "边坡支护" + letter.upper() + "型（本轮未计）", "边坡支护", ["slope_support"], "slope_support",
            "保留原图的边坡、框格梁或锚喷支护对照。\n支护独立工程量按本轮范围明确未计。", fields={}, status="not_in_scope")

    # Preserve original table cells as evidence, not as current geometry.
    tables = evidence["tzk"]["characteristic_tables"]
    pressure_rows = _numeric_table_rows(tables["压力管道特性表"], (1512, 1575),
                                       {"D": 2366.7, "t1": 2406.7, "t2": 2429.3, "B": 2452.5, "b1": 2473.8, "b": 2497.2})
    culvert_rows = _numeric_table_rows(tables["圆管涵特性表"], (1665, 1737),
                                      {"D": 2380, "t1": 2461.6, "t2": 2483.2, "B": 2506.7, "b1": 2528.4, "b": 2550.6})
    siphon_rows = _numeric_table_rows(tables["倒虹管特性表"], (-320, -257),
                                     {"D": 1479.1, "t1": 1492, "t2": 1510.1, "B": 1525.6, "b1": 1543.4, "b": 1564.2})
    rect_rows = _numeric_table_rows(tables["矩形明渠典型断面特性表"], (2813, 2875), {"B": 700.4, "t": 763.3})
    aqueduct_rows = _numeric_table_rows(tables["U型渡槽特性表"], (450, 511), {"R": 657.5, "t": 719.5})
    for s in schemes:
        key = s["scheme_id"]
        if key.startswith(("tzk_pipe_", "tzk_siphon_")) and key not in {"tzk_pipe_b", "tzk_siphon_a"}:
            # In these sections b starts at the concrete support / encasement edge.
            # Only the sand-cradle sections dimension b from the pipe wall.
            note = "本典型无独立砂垫层，采用时替换一般埋管砂垫层；包封、管座及已明确的石渣换填分别按原图计量。"
            s["fields"].update({"construction.bedding_thickness": 0.,
                                "construction.bedding_reference": "pipe_seat_bottom",
                                "construction.working_space_reference": "pipe_foundation"})
            s["source_design_notes"] = [*s.get("source_design_notes", []), note]
            s["applicability_notes"] = [*s.get("applicability_notes", []), note]
            s["version"] = "2026-11-21.1"
        if key in {"tzk_pipe_d", "tzk_pipe_e", "tzk_siphon_d"}:
            s["encasement_uniform_dimension"] = "b1"
        if any(t.startswith("circular") for t in s["section_types"]) and not key.startswith("tzk_bridge_"):
            s["fields"]["construction.installation_mode"] = "buried"
        if key.startswith("tzk_pipe_"):
            letter = key.removeprefix("tzk_pipe_")
            s["dimension_schedules"] = [
                _pipe_schedule(pressure_rows, letter, table="压力管道特性表", section_types=["circular_channel", "circular_siphon", "circular_culvert"], asset_kinds=["pipe", "pressure_pipe", "siphon"]),
                _pipe_schedule(culvert_rows, letter, table="圆管涵特性表", section_types=["circular_culvert"], asset_kinds=["culvert"])]
        elif key.startswith("tzk_siphon_"):
            s["dimension_schedules"] = [_pipe_schedule(siphon_rows, key[-1], table="倒虹管特性表", section_types=["circular_siphon"], asset_kinds=["pipe", "siphon", "pressure_pipe"], siphon=True)]
        elif key.startswith("tzk_rect_"):
            s["dimension_schedules"] = [{"match_field": "section.inner_width", "selection": "exact", "source_table": "矩形明渠典型断面特性表",
                                         "rows": [{"match_value": r["B"], "fields": {"section." + k: r["t"] for k in ("base_thickness", "wall_thickness_left", "wall_thickness_right")},
                                                   "source_handles": r["source_handles"]} for r in rect_rows]}]
        elif key == "tzk_aqueduct_u":
            s["dimension_schedules"] = [{"match_field": "section.inner_radius", "selection": "exact", "source_table": "U型渡槽特性表",
                                         "rows": [{"match_value": r["R"], "fields": {"section." + k: r["t"] for k in ("base_thickness", "wall_thickness_left", "wall_thickness_right")},
                                                   "source_handles": r["source_handles"]} for r in aqueduct_rows]}]
        s["reference_dimensions"] = {**s.get("reference_dimensions", {}), "notice": "原图例示尺寸；不是当前采用尺寸"}
        s["source_table_evidence"] = [{"table": name, "source_bounds": tables[name]["bbox_cad"],
                                       "source_handles": [c["handle"] for c in tables[name]["cells"]]}
                                      for name in s.get("reference_tables", []) if name in tables]
    # Terrain illustrations and cover-depth illustrations are not user choices.
    by_id = {s["scheme_id"]: s for s in schemes}
    rect = deepcopy(by_id["tzk_rect_a"])
    rect.update(scheme_id="tzk_rect_family", title="矩形渠身 · 常规衬砌与边坡", condition="general",
                description="填挖自动判别；半挖半填按外侧临空高度切换原图。\n来源：亭子口A～D，当前净尺寸与构造同步。")
    rect["terrain_variants"] = {code: variant("tzk_rect_" + letter, code, by_id["tzk_rect_"+letter]["fields"])
                                for code, letter in [("cut", "a"), ("fill", "b"), ("mixed", "c")]}
    rect["terrain_variants"]["mixed"]["selectors"] = [
        {"metric": "max_outer_drop_m", "min": 0., "max": 6., "max_inclusive": True,
         **deepcopy(rect["terrain_variants"]["mixed"])},
        {"metric": "max_outer_drop_m", "min": 6., "min_inclusive": False,
         **variant("tzk_rect_d", "mixed", by_id["tzk_rect_d"]["fields"], required_fields=["section.foundation_replacement_profile"])}]
    rect["terrain_variants"]["mixed"]["metric_definition"] = "渠顶至外侧永久边坡坡脚原地面的竖向落差"
    pipe_hill = deepcopy(by_id["tzk_pipe_f"])
    pipe_hill.update(scheme_id="tzk_pipe_hillside", title="傍山管道 · 混凝土管座", condition="hillside",
                     description="120°混凝土管座；全挖或半挖半填按真实地形判别。\n来源：亭子口F/G，净管径随水面线。")
    pipe_hill["constraints"]["terrain_mode"] = "automatic"
    pipe_hill["terrain_variants"] = {code: variant("tzk_pipe_"+letter, code, by_id["tzk_pipe_"+letter]["fields"])
                                     for code, letter in [("cut", "f"), ("mixed", "g")]}
    box_family = deepcopy(by_id["tzk_box_general"])
    box_family.update(scheme_id="tzk_box_family", title="矩形暗涵 · 常规埋设", condition="general",
                      description="40cm C25W6F50主体，按实际覆土深度联动原图。\n来源：亭子口；附属钢筋、止水、支护未计。")
    box_family["selectors"] = [
        {"metric": "cover_depth_m", "max": 2., "max_inclusive": False,
         **{k: deepcopy(v) for k,v in by_id["tzk_box_road"].items() if k.startswith("source_")},
         "label": "覆土小于2m", "fields": deepcopy(box_family["fields"]), "required_fields": []},
        {"metric": "cover_depth_m", "min": 2., "min_inclusive": True,
         **{k: deepcopy(v) for k,v in by_id["tzk_box_general"].items() if k.startswith("source_")},
         "label": "覆土不小于2m", "fields": deepcopy(box_family["fields"]), "required_fields": []}]
    box_family["metric_definition"] = "当前桩中心原地面高程减矩形暗涵结构外顶高程"
    removed = {"tzk_rect_a", "tzk_rect_b", "tzk_rect_c", "tzk_rect_d", "tzk_pipe_f", "tzk_pipe_g", "tzk_box_road", "tzk_box_general"}
    schemes = [s for s in schemes if s["scheme_id"] not in removed] + [rect, pipe_hill, box_family]
    return {"schema": "engineering_section_schemes_1.0", "revision": REVISION,
            "net_dimension_policy": "follow_waterline_with_explicit_user_overrides",
            "terrain_policy": "actual_terrain_automatic_cut_mixed_fill",
            "uncounted_items": UNCOUNTED, "source_drawings": [{k: x[k] for k in ("drawing_id", "title", "file_name", "sha256")} for x in drawings],
            "schemes": schemes, "coverage": {"original_section_count": len(sources), "scheme_count": len(schemes),
                                               "source_counts": dict(Counter(x[0] for x in CROPS.values())),
                                               "source_sections": sources,
                                               "scope_note": "完整登记典型横断面；钢筋横剖作附属对照。显示覆盖不代表缺参项目已完成算量。"}}, evidence


def render_previews(catalog, only=None):
    import ezdxf
    from ezdxf import bbox
    from ezdxf.addons.drawing import Frontend, RenderContext, config, layout, recorder, svg
    from ezdxf.math import BoundingBox2d
    preview_root = RESOURCE / "section_previews"
    preview_root.mkdir(exist_ok=True)
    reports = []
    sources = catalog["coverage"]["source_sections"]
    validate_crop_windows({key: (item["drawing_id"], item["source_layout"],
                                item["source_bounds"], item["source_title_handle"])
                           for key, item in sources.items()})
    for drawing in catalog["source_drawings"]:
        did = drawing["drawing_id"]
        selected = {key: value for key, value in sources.items() if value["drawing_id"] == did and (not only or key in only)}
        if not selected:
            continue
        source_file = ROOT / "横断面图+算量" / drawing["file_name"]
        digest = hashlib.sha256(source_file.read_bytes()).hexdigest()
        if digest != drawing["sha256"]:
            raise ValueError("Original DXF bytes changed: " + drawing["file_name"])
        print("READ", did, flush=True)
        doc = ezdxf.readfile(source_file)
        # A CJK font replacement changes presentation only, in this in-memory reader.
        # SVG stores filled glyph paths, so viewer fonts are not a dependency.
        for style in doc.styles:
            style.dxf.font = "simsun.ttc"
            style.dxf.bigfont = ""
        for entity in doc.entitydb.values():
            if entity.dxftype() == "MTEXT":
                entity.dxf.bg_fill = 0
                entity.text = re.sub(r"\\U\+([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), entity.text)
            elif entity.dxftype() in {"TEXT", "ATTRIB", "ATTDEF"}:
                entity.dxf.text = re.sub(r"\\U\+([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), entity.dxf.text)
        for layout_name in sorted({x["source_layout"] for x in selected.values()}):
            group = {key: value for key, value in selected.items() if value["source_layout"] == layout_name}
            source_layout = doc.layouts.get(layout_name)
            windows = [BoundingBox2d((x["source_bounds"][:2], x["source_bounds"][2:])) for x in group.values()]
            cache = bbox.Cache()
            keep = []
            annotations = []
            for entity in source_layout:
                if not _preview_entity_allowed(did, entity):
                    continue
                try:
                    bounds = bbox.extents([entity], fast=True, cache=cache)
                    if bounds.has_data and any(w.has_intersection(bounds) for w in windows):
                        keep.append(entity)
                        if entity.dxftype() in {"TEXT", "MTEXT", "DIMENSION"}:
                            annotations.append((entity.dxf.handle, [bounds.extmin.x, bounds.extmin.y,
                                                                   bounds.extmax.x, bounds.extmax.y]))
                except (ValueError, TypeError, ArithmeticError):
                    continue
            # Check every requested crop before writing any of this layout's SVGs.
            for key, item in group.items():
                validate_preview_annotations(key, item["source_bounds"], annotations)
            context = RenderContext(doc)
            context.set_current_layout(source_layout)
            context.current_layout_properties.set_colors("#ffffff", "#000000")
            out = recorder.Recorder()
            out.set_background("#ffffff")
            configuration = config.Configuration(background_policy=config.BackgroundPolicy.WHITE,
                                                  color_policy=config.ColorPolicy.COLOR,
                                                  lineweight_scaling=.45, min_lineweight=.04,
                                                  max_flattening_distance=.015)
            class PaperFrontend(Frontend):
                def override_properties(self, entity, properties):
                    properties.color = "#000000"
            # Wipeouts are assigned the white layout background *after* this
            # property hook. A global BLACK policy would turn their masks black.
            PaperFrontend(context, out, config=configuration, bbox_cache=cache).draw_entities(keep)
            player = out.player()
            print("VECTORS", did, layout_name, len(keep), len(out.records), flush=True)
            for key, item in group.items():
                bounds = item["source_bounds"]
                cropped = player.copy()
                cropped.crop_rect(bounds[:2], bounds[2:], .02)
                backend = svg.SVGBackend()
                cropped.replay(backend)
                width, height = bounds[2]-bounds[0], bounds[3]-bounds[1]
                text = backend.get_string(layout.Page(300, 300*height/width),
                                          settings=layout.Settings(crop_at_margins=True,
                                                                   min_stroke_width=.035, max_stroke_width=.4,
                                                                   output_coordinate_space=100000),
                                          render_box=BoundingBox2d((bounds[:2], bounds[2:])))
                # Dimension-block glyph colours are resolved after the frontend
                # hook. Normalize final vector paint while preserving white
                # wipeouts, without changing DXF entities or any geometry.
                text = re.sub(r"#[0-9a-fA-F]{6}", lambda m: "#ffffff" if m[0].lower() == "#ffffff" else "#111111", text)
                path = RESOURCE / item["source_preview"]
                path.write_text(text, encoding="utf-8")
                reports.append({"crop_id": key, "file": str(path.relative_to(ROOT)), "bytes": path.stat().st_size,
                                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "source_sha256": digest,
                                "source_layout": layout_name, "source_bounds": bounds, "record_count": len(cropped.records)})
                print("CROP", key, len(cropped.records), flush=True)
    return reports


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--render", action="store_true")
    parser.add_argument("--only", nargs="*")
    parser.add_argument("--output-dir", type=Path, default=OUTPUT,
                        help="Evidence directory; use a new directory for each preview revision")
    args = parser.parse_args()
    catalog, evidence = compile_catalog()
    _write(RESOURCE / "section_schemes.json", catalog)
    _write(args.output_dir / "source_section_inventory.json", catalog["coverage"])
    if args.render:
        reports = render_previews(catalog, set(args.only) if args.only else None)
        _write(args.output_dir / ("preview_render_selected.json" if args.only else "preview_render_manifest.json"), reports)
    # Saved artifact is read back, and source identities are checked independently.
    sys.path.insert(0, str(ROOT))
    from 土石方计算.services.section_scheme_catalog import load_section_scheme_catalog
    loaded = load_section_scheme_catalog()
    _write(args.output_dir / "catalog_readback.json", {"scheme_count": len(loaded["schemes"]),
                                             "original_section_count": len(loaded["coverage"]["source_sections"]),
                                             "revision": loaded["revision"], "source_drawings": loaded["source_drawings"]})
    print("SAVED", len(loaded["schemes"]), "schemes;", len(CROPS), "individual original sections", flush=True)


if __name__ == "__main__":
    main()
