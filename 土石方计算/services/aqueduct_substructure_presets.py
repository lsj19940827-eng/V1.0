"""渡槽下部结构项目模板（尺寸为米，x 顺槽，y 横槽，台阶自下而上）。"""
from copy import deepcopy
from math import isfinite


CONTRACT = "aqueduct_substructure_2.0"
SIDES = ("left", "right", "front", "back")
KINDS = ("stepped_spread", "pile_tie_beam", "pile_cap", "end_abutment")


DIMENSION_LABELS = {
    "rows_longitudinal":"顺槽柱排数", "cols_transverse":"横槽柱列数", "col_spacing_y":"横槽柱中心距",
    "col_spacing_x":"顺槽柱中心距", "col_width_y":"单柱横宽", "col_depth_x":"单柱顺厚",
    "cap_enabled":"设置盖梁", "cap_width_y":"盖梁横宽", "cap_depth_x":"盖梁顺长", "cap_seat_clear_y":"挡块间净宽",
    "cap_center_depth":"盖梁中段厚", "cap_col_join_depth":"柱顶分界深", "cap_haunch":"盖梁内侧加腋",
    "cap_outer_straight_h":"盖梁外直段高", "cap_outer_taper_h":"盖梁外斜段高",
    "cap_long_straight_h":"盖梁顺向直段高", "cap_long_taper_h":"盖梁顺向削坡高",
    "keeper_enabled":"设置挡块", "keeper_height":"挡块高", "keeper_top_width":"挡块顶宽", "keeper_inner_step_h":"挡块内脚高",
    "beam_enabled":"设置联系横梁", "beam_clear_vertical":"横梁层间净距", "beam_min_bottom_clear":"最下层最小净高",
    "beam_max_bottom_clear":"底层加设阈值", "beam_y_width_x":"横槽梁顺宽", "beam_y_height":"横槽梁高",
    "beam_x_width_y":"顺槽梁横宽", "beam_x_height":"顺槽梁高", "beam_haunch":"横梁端部加腋",
    "concrete_grade":"混凝土等级", "bedding_grade":"垫层等级", "bedding_thickness":"垫层厚度", "bedding_extension":"垫层外伸",
    "shared_across_columns":"各柱共用整体基础", "excavate_pit":"计算基坑", "cap_length_x":"承台顺长",
    "cap_thickness":"承台厚度", "pile_diameter":"桩径", "pile_rows_x":"桩排数", "pile_cols_y":"每排桩数",
    "pile_count_y":"横向桩数", "pile_spacing_x":"顺向桩距", "pile_spacing_y":"横向桩距", "pile_length_m":"设计桩长",
    "pile_head_embed_m":"桩头锚入长度", "concrete_grade_pile":"桩身等级", "concrete_grade_tie":"系梁等级",
    "concrete_grade_cap":"承台等级", "cap_top_offset_m":"桩基顶面相对地面高差", "tie_beam_enabled":"设置桩顶横系梁",
    "tie_beam_width_x":"系梁顺宽", "tie_beam_height":"系梁高", "tie_beam_overlap_deduction":"扣除系梁与桩相交体积",
    "tie_beam_excavate_if_buried":"埋地系梁计算基坑", "width_y":"基础横宽", "length_x":"基础顺长", "thickness":"基础厚度",
    "underfill_enabled":"启用基底换填", "underfill_grade":"换填等级", "allow_boundary_overhang":"允许端部外伸",
    "pile_length_mode":"桩长模式", "bearing_actual_height_m":"实际支座高",
}


def _frame(double=False, small=False):
    return dict(
        frame_kind="double" if double else "single", rows_longitudinal=2 if double else 1,
        cols_transverse=2, col_spacing_y=2.10, col_spacing_x=1.15 if double else 0.,
        col_width_y=.40 if small else .45, col_depth_x=.45 if double else (.60 if small else .70),
        cap_enabled=True, cap_width_y=2.95 if double else 2.86, cap_seat_clear_y=2.50,
        cap_depth_x=1.60 if double else 1.20, cap_center_depth=.70 if double else .50,
        cap_col_join_depth=.70 if double else .60, cap_haunch=.20 if double else .15,
        cap_outer_straight_h=.35 if double else .40, cap_outer_taper_h=.55 if double else .20,
        cap_long_straight_h=.70 if double else .30, cap_long_taper_h=0. if double else .30,
        # DXF 顶点横坐标 1.321132697、内脚标高 0.080316914，保留原始精度。
        keeper_enabled=True, keeper_height=.50,
        keeper_top_width=(1.475 if double else 1.43) - 1.321132697,
        keeper_inner_step_h=0. if double else .080316914,
        beam_enabled=True, beam_mode="auto_clear", beam_clear_vertical=2.,
        beam_min_bottom_clear=1., beam_max_bottom_clear=3.60 if double else 3.35,
        beam_y_width_x=.45 if double else .28, beam_y_height=.60 if double else .35,
        beam_x_width_y=.45 if double else 0., beam_x_height=.60 if double else 0.,
        beam_haunch=.20 if double else .15, concrete_grade="C25F50",
    )


def _foundation(kind, **kwargs):
    return dict(foundation_kind=kind, concrete_grade="C25F50", bedding_grade="C20",
                bedding_thickness=0., bedding_extension=0., excavate_pit=True) | kwargs


def _tier(width, length, thickness):
    return dict(width_y=width, length_x=length, thickness=thickness)


def builtin_presets():
    """Return independent editable JSON records, retaining drawing provenance."""
    rows = (
        ("YDS_S1_SPREAD", "低单排架 · 两级板基", "5-3-119", _frame(small=True),
         _foundation("stepped_spread", shared_across_columns=True, bedding_thickness=.10,
                     tiers=[_tier(4.90, 3.40, .60), _tier(3.70, 2., .60)])),
        ("YDS_S2_SPREAD", "中单排架 · 两级板基", "5-3-119", _frame(),
         _foundation("stepped_spread", shared_across_columns=True, bedding_thickness=.10,
                     tiers=[_tier(5.35, 3.70, .60), _tier(3.95, 2.20, .60)])),
        ("YDS_SP_PILE", "中单排架 · 双桩横系梁", "5-3-121（柱厚按底/平面）", _frame(),
         _foundation("pile_tie_beam", pile_diameter=1., pile_count_y=2, pile_spacing_y=2.10,
                     pile_length_mode="rock_socket", pile_length_m=13., cap_top_offset_m=0.,
                     tie_beam_enabled=True, tie_beam_width_x=.80, tie_beam_height=1.,
                     tie_beam_overlap_deduction=True, tie_beam_excavate_if_buried=True,
                     concrete_grade_pile="C25", concrete_grade_tie="C25F50")),
        ("YDS_DP_PILE", "高双排架 · 四桩承台", "5-3-120", _frame(double=True),
         _foundation("pile_cap", cap_width_y=4.50, cap_length_x=3.90, cap_thickness=1.40,
                     pile_diameter=1., pile_rows_x=2, pile_cols_y=2, pile_spacing_x=2.10,
                     pile_spacing_y=2.10, pile_length_mode="rock_socket", pile_length_m=13.,
                     cap_top_offset_m=0., pile_head_embed_m=0.,
                     concrete_grade_cap="C25F50", concrete_grade_pile="C25")),
        ("YDS_END_BASE", "端部支承基础（无排架柱）", "5-3-103（端基示意）",
         dict(frame_kind="none", rows_longitudinal=0, cols_transverse=0, cap_enabled=False,
              keeper_enabled=False, beam_enabled=False, concrete_grade=""),
         _foundation("end_abutment", width_y=3., length_x=2., thickness=1., bearing_spacing_y=2.10,
                     underfill_enabled=False, underfill_grade="C15", allow_boundary_overhang=True)),
    )
    return {key: dict(preset_id=key, name=name, source="参考施工图 " + source,
                      frame=frame, foundation=foundation) for key, name, source, frame, foundation in rows}


def default_layout():
    """Reference inputs for an explicitly created v2 layout. Stations are project inputs."""
    return {
        "schema_version": 2, "contract": CONTRACT, "mode": "explicit", "piers": [],
        "stations": [], "custom_presets": {}, "include_end_supports": True,
        "top_interface": dict(invert_to_rib_bottom_m=.80, bearing_and_pad_height_m=.20,
                              bearing_pad_count=2, bearing_pad_length_m=.40, bearing_pad_width_m=.40,
                              bearing_pad_include_in_concrete=False, bearing_design_capacity_mn=.35,
                              sync_from_body=True),
        "geology": dict(method="surface_vertical_offset", overburden_thickness_m=2.,
                        strong_top_depth_m=2., strong_bottom_depth_m=6., weak_bottom_depth_m=None,
                        bearing_layer="strong",
                        bedrock_slope_check=dict(enabled=True, slope_diff_threshold_m=1.,
                                                 flat_embedment_m=2., slope_center_embedment_m=2.,
                                                 slope_edge_embedment_m=1., slope_horizontal_cover_m=1.),
                        pile_rock_socket=dict(bearing_layer="weak", min_socket_depth_m=4.,
                                              min_pile_length_m=6., length_round_step_m=.5)),
        "pit_defaults": dict(working_space=dict.fromkeys(SIDES, .5), slope_mode="stratified",
                             overburden_slope=dict.fromkeys(SIDES, 1.5), rock_slope=dict.fromkeys(SIDES, .5),
                             backfill_top_clearance_below_frame_top_m=.20),
        "auto_selection_rules": dict(enabled=True, pile_switch_overburden_m=4., bands=[
            dict(max_H_m=10., spread_preset="YDS_S1_SPREAD", pile_preset="YDS_SP_PILE"),
            dict(max_H_m=15., spread_preset="YDS_S2_SPREAD", pile_preset="YDS_SP_PILE"),
            dict(max_H_m=25., spread_preset="YDS_DP_PILE", pile_preset="YDS_DP_PILE")]),
    }


def yingdingshan_piers(source_start):
    """按总图 5-3-103 与排架详图返回营顶山 206 m 的逐墩设计输入。"""
    start = number(source_start, "渡槽进口桩号")
    stations = (4,12,26,40,54,68,82,96,110,124,138,152,166,180,194,202)
    heights = (0,4.6,9.5,13.6,13.1,16.6,18.1,18.1,16.7,14.9,14.,13.5,11.,12.5,6.5,0)
    end, small, large, twin, four = ("YDS_END_BASE","YDS_S1_SPREAD","YDS_S2_SPREAD","YDS_SP_PILE","YDS_DP_PILE")
    types = (end,small,small,large,twin,four,four,four,four,twin,twin,twin,twin,large,small,end)
    piers = []
    for i,(station,height,kind) in enumerate(zip(stations,heights,types),1):
        overrides = {"frame_height_m":height}
        if kind in (twin,four):
            overrides["pile_length_m"] = 13.
        piers.append(dict(pier_id=f"pier-{i:02d}", label=f"{i}#", station=start+station,
                          preset_id=kind, elevation_mode="explicit_height", overrides=overrides))
    return piers


def number(value, label, *, minimum=None, positive=False, integer=False):
    try:
        if isinstance(value, bool):
            raise ValueError
        result = float(value)
        if not isfinite(result) or (positive and result <= 0) or (minimum is not None and result < minimum):
            raise ValueError
        if integer:
            if not result.is_integer():
                raise ValueError
            return int(result)
        return result
    except (TypeError, ValueError, OverflowError) as exc:
        label = DIMENSION_LABELS.get(label,label)
        expected = ("正整数" if integer else "正数") if positive else ("整数" if integer else "有限数值")
        if minimum is not None:
            expected = f"不小于 {minimum:g} 的" + ("整数" if integer else "数值")
        raise ValueError(f"请将{label}填写为{expected}") from exc


def get_preset(preset_id, custom_presets=None):
    presets = builtin_presets()
    if preset_id in presets:
        return presets[preset_id]
    if preset_id in (custom_presets or {}):
        return resolve_preset(custom_presets[preset_id])
    raise ValueError(f"缺少下部结构模板 {preset_id}")


def apply_pier_overrides(preset, overrides=None):
    """Apply per-pier dimension and grade overrides to a copy of the project preset."""
    result = deepcopy(preset)
    overrides = overrides or {}
    for group in ("frame", "foundation"):
        if not isinstance(result.get(group), dict) or not isinstance(overrides.get(group, {}), dict):
            raise ValueError("请补齐模板中的排架参数" if group == "frame" else "请补齐模板中的基础参数")
        result[group].update(deepcopy(overrides.get(group, {})))
    for key, group, field in (
        ("concrete_grade_frame", "frame", "concrete_grade"),
        ("concrete_grade_foundation", "foundation", "concrete_grade"),
        ("concrete_grade_pile", "foundation", "concrete_grade_pile"),
        ("concrete_grade_bedding", "foundation", "bedding_grade"),
    ):
        if overrides.get(key) is not None:
            result[group][field] = str(overrides[key])
            if key == "concrete_grade_foundation":
                for item in ("concrete_grade_tie", "concrete_grade_cap"):
                    if item in result[group]:
                        result[group][item] = str(overrides[key])
    frame = result["frame"]
    for count_key,spacing_key in (("rows_longitudinal","col_spacing_x"),("cols_transverse","col_spacing_y")):
        if frame.get(count_key) == 1 and not isinstance(frame.get(spacing_key),(int,float)):
            frame[spacing_key] = 0.
    return result


def resolve_preset(preset, overrides=None):
    result = apply_pier_overrides(preset, overrides)
    validate_preset(result)
    return result


def validate_preset(record):
    frame, fd = record["frame"], record["foundation"]
    kind = fd.get("foundation_kind")
    if kind not in KINDS or frame.get("frame_kind") not in {"single", "double", "custom", "none"}:
        raise ValueError("排架或基础型式无效")
    if frame["frame_kind"] != "none":
        rows = number(frame.get("rows_longitudinal"), "排数", positive=True, integer=True)
        cols = number(frame.get("cols_transverse"), "列数", positive=True, integer=True)
        if rows * cols > 1000:
            raise ValueError("单墩柱数超过1000")
        for axis, count, size, spacing in (("横", cols, "col_width_y", "col_spacing_y"),
                                           ("顺", rows, "col_depth_x", "col_spacing_x")):
            dim = number(frame.get(size), axis + "柱宽", positive=True)
            if count > 1 and number(frame.get(spacing), axis + "柱距", positive=True) <= dim:
                raise ValueError(axis + "向柱净距须大于0")
        if frame.get("cap_enabled"):
            for field in ("cap_width_y", "cap_depth_x", "cap_center_depth",
                          "cap_col_join_depth", "cap_outer_straight_h"):
                number(frame.get(field), field, positive=True)
            for field in ("cap_haunch", "cap_outer_taper_h", "cap_long_straight_h", "cap_long_taper_h"):
                number(frame.get(field), field, minimum=0)
            outer_y = (cols-1) * frame["col_spacing_y"] + frame["col_width_y"]
            outer_x = (rows-1) * frame["col_spacing_x"] + frame["col_depth_x"]
            if frame["cap_width_y"] < outer_y-1e-9 or frame["cap_depth_x"] < outer_x-1e-9:
                raise ValueError("盖梁长宽小于柱外包")
            if frame.get("keeper_enabled"):
                number(frame.get("cap_seat_clear_y"), "挡块间净宽", positive=True)
                kt = number(frame.get("keeper_top_width"), "挡块顶宽", positive=True)
                kh = number(frame.get("keeper_height"), "挡块高", positive=True)
                step = number(frame.get("keeper_inner_step_h"), "挡块内脚高度", minimum=0)
                if frame["cap_seat_clear_y"]+2*kt > frame["cap_width_y"]+1e-9 or step > kh:
                    raise ValueError("挡块超出盖梁构造范围")
        if frame.get("beam_enabled"):
            for field in ("beam_y_height", "beam_y_width_x", "beam_clear_vertical"):
                number(frame.get(field), field, positive=True)
            for field in ("beam_min_bottom_clear", "beam_haunch"):
                number(frame.get(field), field, minimum=0)
            for count, spacing, dim in ((cols, "col_spacing_y", "col_width_y"),
                                        (rows, "col_spacing_x", "col_depth_x")):
                if count > 1 and 2*frame["beam_haunch"] > frame[spacing]-frame[dim]+1e-9:
                    raise ValueError("两端横梁加腋超出柱间净距")
            if rows > 1:
                for field in ("beam_x_height", "beam_x_width_y"):
                    number(frame.get(field), field, positive=True)
    for field in ("bedding_thickness", "bedding_extension"):
        number(fd.get(field, 0), field, minimum=0)
    if kind == "stepped_spread" or (kind == "end_abutment" and fd.get("tiers")):
        tiers = fd.get("tiers")
        if not isinstance(tiers, list) or not 1 <= len(tiers) <= 3:
            raise ValueError("基础须明确1至3阶尺寸")
        for i, tier in enumerate(tiers):
            for key in ("width_y", "length_x", "thickness"):
                number(tier.get(key), f"第{i+1}阶{DIMENSION_LABELS[key]}", positive=True)
                if i and key != "thickness" and tier[key] > tiers[i-1][key]:
                    raise ValueError("基础上阶长宽须在下阶外缘内")
    if kind == "end_abutment" and not fd.get("tiers"):
        for field in ("width_y", "length_x", "thickness"):
            number(fd.get(field), field, positive=True)
    if kind == "pile_cap":
        for field in ("cap_length_x", "cap_width_y", "cap_thickness"):
            number(fd.get(field), "承台横宽" if field=="cap_width_y" else field, positive=True)
    if kind in ("pile_tie_beam", "pile_cap"):
        diameter = number(fd.get("pile_diameter"), "桩径", positive=True)
        nc = number(fd.get("pile_cols_y", fd.get("pile_count_y")), "横向桩数", positive=True, integer=True)
        nr = number(fd.get("pile_rows_x", 1), "纵向桩数", positive=True, integer=True)
        if nr*nc > 1000:
            raise ValueError("单墩桩数超过1000")
        for count, axis in ((nr, "x"), (nc, "y")):
            if count > 1 and number(fd.get("pile_spacing_"+axis), "桩距", positive=True) < diameter:
                raise ValueError("群桩桩身相交")
        if kind == "pile_tie_beam":
            if nr != 1 or nc != 2:
                raise ValueError("双桩横系梁须使用单排双桩")
            if fd.get("tie_beam_enabled"):
                if number(fd.get("tie_beam_width_x"), "系梁宽", positive=True) > diameter:
                    raise ValueError("桩顶横系梁弦宽超过桩径")
                number(fd.get("tie_beam_height"), "系梁高", positive=True)


def save_custom_preset(custom_presets, record):
    key = str(record.get("preset_id", "")).strip()
    if not key or key in builtin_presets() or not str(record.get("name", "")).strip():
        raise ValueError("请填写独立的项目模板编号和名称")
    name = record["name"].strip().casefold()
    if any(preset_id != key and row["name"].strip().casefold() == name for preset_id,row in (custom_presets or {}).items()):
        raise ValueError("已有同名构造预设，请使用其他名称")
    return {**deepcopy(custom_presets or {}), key: resolve_preset(record)}


def select_preset(height, overburden, rules):
    height = number(height, "试算排架高")
    threshold = number(rules.get("pile_switch_overburden_m"), "桩基覆盖层阈值", minimum=0)
    key = "pile_preset" if number(overburden, "覆盖层厚度", minimum=0) >= threshold else "spread_preset"
    bands = sorted(rules["bands"], key=lambda band: number(band["max_H_m"], "分档高度", positive=True))
    if not bands:
        raise ValueError("请填写排架自动选型分档")
    return next((band[key] for band in bands if height <= band["max_H_m"]), bands[-1][key])
