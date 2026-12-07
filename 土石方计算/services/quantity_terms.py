"""工程量参数的界面及交付名称。"""
import re

_FIELD_LABELS = {
    "gate_length": "闸长",
    "gate_station": "闸中心桩号",
    "gate_lining_multiplier": "衬砌厚度倍率",
    "base_thickness": "底板厚度",
    "roof_thickness": "顶板厚度",
    "wall_thickness_left": "左侧壁厚",
    "wall_thickness_right": "右侧壁厚",
    "wall_thickness": "壁厚",
    "outer_diameter": "施工外径",
    "inner_width": "净宽",
    "inner_height": "净高",
    "inner_diameter": "净径",
    "inner_radius": "净半径",
    "bottom_width": "底宽",
    "wall_height": "直墙高度",
    "arch_angle_degrees": "拱部圆心角",
    "pipe_spacing": "并管间距",
    "installation_mode": "敷设方式",
    "working_space_left": "左侧施工工作面宽度",
    "working_space_right": "右侧施工工作面宽度",
    "bedding_thickness": "垫层厚度",
    "bedding_extension": "垫层外伸",
    "excavation_slope_left": "左侧开挖坡比",
    "excavation_slope_right": "右侧开挖坡比",
    "bank_top_width_left": "左侧渠顶宽度",
    "bank_top_width_right": "右侧渠顶宽度",
    "bank_slope_left": "左侧外坡",
    "bank_slope_right": "右侧外坡",
    "target_mode": "回填完成面",
    "rock_class": "围岩类别",
    "lining_thickness": "衬砌厚度",
    "shotcrete_thickness": "喷混凝土厚度",
    "overbreak_thickness": "超挖厚度",
    "cover_depth": "管顶埋深",
    "final_cover_depth": "完成面覆土厚度",
    "excavation_clearance": "开挖预留间隙",
}


def construction_field_label(field):
    key = field.rsplit(".", 1)[-1]
    return _FIELD_LABELS.get(key, "施工参数（见断面参数页）")


_MESSAGE_FIELDS = {
    "design_profile": "纵断面高程/轴线",
    "station_range": "施工起止桩号",
    "section.inner_width": "净空宽度",
    "section.inner_height": "净空高度",
    "section.inner_radius": "净内半径",
    "section.inner_diameter": "水力内径",
    "section.outer_diameter": "施工外径",
    "section.material": "管材",
    "section.base_thickness": "底板/底弧厚度",
    "section.wall_thickness_left": "左墙/衬砌厚度",
    "section.lining_thickness": "墙拱衬砌厚度",
    "section.shotcrete_thickness": "喷护厚度",
    "section.rock_class": "围岩衬砌方案",
    "construction.excavation_clearance": "超挖预留厚度",
    "section.material_specs.bedding": "砂垫层材料参数",
    "section.material_specs": "材料参数",
    "section.wall_thickness_right": "右墙/衬砌厚度",
    "section.roof_thickness": "顶板/拱圈厚度",
    "section.bottom_length": "坑底总长",
    "section.bottom_width": "坑底总宽",
    "section.floor_elevation": "坑底高程",
    "section.foundation_length": "基础长度",
    "section.foundation_width": "基础宽度",
    "section.foundation_height": "基础高度",
    "section.pipe_spacing": "管间净距",
    "construction.bedding_thickness": "垫层厚度",
    "construction.bedding_extension": "垫层外伸",
    "construction.target_mode": "施工完成面方式",
    "construction.installation_mode": "管道敷设方式",
    "construction.excavation_base_mode": "开挖底面方式",
    "construction.cover_depth": "管顶埋深",
    "construction.excavation_layer_mode": "简化分层开挖方式",
    "construction.overburden_thickness": "覆盖层竖直厚度",
    "construction.topsoil_stripping_thickness_m": "表土剥离厚度",
}
for _side, _label in (("left", "左侧"), ("right", "右侧"), ("front", "前侧"), ("back", "后侧")):
    for _prefix, _name in (
        ("working_space_", "施工工作面宽度"), ("excavation_slope_", "开挖坡比"),
        ("excavation_stages_", "开挖分级与马道"), ("overburden_slope_", "覆盖层开挖坡比"),
        ("bedrock_slope_", "基岩开挖坡比"), ("bank_top_width_", "平台宽度"),
        ("bank_slope_", "填筑坡比"), ("bank_stages_", "填筑分级与马道"),
    ):
        _MESSAGE_FIELDS["construction." + _prefix + _side] = _label + _name

_FIELD_TOKEN = re.compile(r"(?<![a-zA-Z0-9_])(?:(?:section|construction)(?:\.[a-z][a-z0-9_]*)+|design_profile|station_range)(?![a-zA-Z0-9_])")
_BARE_PARAMETER = re.compile(r"(参数[：:\s]+)([a-z][a-z0-9_]*)")


_HEADER_UNIT = re.compile(r"(?<=[\u3400-\u9fff）)A-Za-z0-9])\s*[（(]?\s*(mm|m³|m²|m3|m2|m)\s*[）)]?$")


def quantity_headers(headers):
    units = {"m3": "m³", "m2": "m²"}
    return [_HEADER_UNIT.sub(lambda m: "（" + units.get(m[1], m[1]) + "）", name.replace("止桩", "终桩"))
            for name in headers]


def route_display_name(identity):
    value = str(identity or "")
    match = re.fullmatch(r"route-(\d+)", value)
    return f"线路 {match[1]}" if match else value


def quantity_message(message):
    """Translate technical field paths in issues shown in the UI and workbook."""
    value = _FIELD_TOKEN.sub(lambda m: _MESSAGE_FIELDS.get(m[0]) or construction_field_label(m[0]), str(message))
    value = value.replace("（left/right）", "（桩号前后两侧）").replace("人工夯填", "人工夯实")
    value = re.sub(r"内部\s*K([+-]?\d+\+\d{3}(?:\.\d+)?)", r"桩号 \1（待核对前缀）", value)
    return _BARE_PARAMETER.sub(lambda m: m[1] + construction_field_label(m[2]), value)
