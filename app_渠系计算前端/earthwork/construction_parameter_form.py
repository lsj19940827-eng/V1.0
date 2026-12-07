"""Construction parameter fields, linked geometry controls and component editors."""
from __future__ import annotations

import copy
import math

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton, QScrollArea,
    QSplitter, QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget,
)

from 土石方计算.services.topsoil_quantities import (
    DEFAULT_TOPSOIL_STRIPPING_THICKNESS_M, TOPSOIL_STRIPPING_THICKNESS_KEY, topsoil_stripping_applicable,
)
from .aqueduct_scope import AQUEDUCT_TYPES
from .aqueduct_widgets import dimension_text
from .section_scheme_view import SectionSchemeView
from .theme import set_role


_FIELD_NAMES = {
    "nominal_diameter_m": "公称直径 DN",
    "inner_width": "净宽", "inner_height": "净高", "inner_radius": "净半径",
    "inner_diameter": "净内径", "outer_diameter": "施工外径", "wall_height": "直墙净高",
    "base_thickness": "底板厚度", "wall_thickness": "管壁厚度", "lining_thickness": "衬砌厚度",
    "wall_thickness_left": "左墙厚度", "wall_thickness_right": "右墙厚度",
    "roof_thickness": "顶板厚度", "u_bottom_thickness": "U形底弧厚度",
    "top_thickness": "顶板厚度", "side_slope": "内边坡 1:m", "inner_side_slope": "内边坡 1:m",
    "bedding_thickness": "垫层厚度", "bedding_extension": "垫层外伸",
    "working_space_left": "左工作面", "working_space_right": "右工作面",
    "excavation_slope_left": "左开挖坡比 1:m", "excavation_slope_right": "右开挖坡比 1:m",
    "excavation_clearance": "开挖预留",
    "bank_top_width_left": "左平台宽", "bank_top_width_right": "右平台宽",
    "bank_slope_left": "左填坡 1:m", "bank_slope_right": "右填坡 1:m",
    "compound_lower_height": "平台距渠底高度", "compound_bench_width": "复式断面平台宽",
    "compound_lower_slope": "左下内坡 1:m", "compound_upper_slope": "左上内坡 1:m",
    "compound_right_slope": "右内坡 1:m",
    "overburden_thickness": "覆盖层竖直厚度", "shotcrete_thickness": "喷护厚度",
    TOPSOIL_STRIPPING_THICKNESS_KEY: "表土剥离厚度",
    "support_angle": "管床包角（°）", "width": "宽度", "height": "高度",
    "thickness": "厚度", "extension": "外伸", "pipe_count": "管道根数",
    "pipe_spacing": "管间净距", "arch_angle_degrees": "拱圆心角（°）",
    "u_angle": "U形圆弧角（°）", "bottom_radius": "底弧半径",
    "bottom_width": "底部净宽", "u_arc_angle_degrees": "U形圆弧角（°）",
    "u_side_angle_degrees": "U形直线段角（°）", "side_thickness": "侧面包封厚度",
    "bottom_thickness": "底部包封厚度", "foundation_replacement_thickness": "换填厚度",
    "foundation_replacement_width": "换填宽度", "retaining_wall_profile": "挡墙断面轮廓",
    "foundation_replacement_profile": "基础换填轮廓", "floor_steps": "开挖底部台阶",
    "discrete_components": "沿线独立构件",
    "gabion_profile": "格宾石笼断面轮廓", "fill_membrane_confirmed": "全填段防渗做法核定",
    "source_review_confirmed": "原图效力核定",
    "fill_membrane_mode": "全填段防渗做法",
    "rockfill_profile": "大块石回填轮廓",
}
_NET_FIELDS = {"inner_width", "inner_height", "inner_radius", "inner_diameter", "wall_height",
               "side_slope", "inner_side_slope", "arch_angle_degrees", "u_angle", "bottom_radius",
               "bottom_width", "u_arc_angle_degrees", "u_side_angle_degrees"}
_NET_FIELDS.update(("compound_lower_height", "compound_bench_width", "compound_lower_slope",
                    "compound_upper_slope", "compound_right_slope"))
_ORDINARY_BODY_FIELDS = {"section." + key for key in _NET_FIELDS | {
    "wall_thickness", "wall_thickness_left", "wall_thickness_right", "base_thickness",
    "u_bottom_thickness", "lining_thickness", "roof_thickness", "top_thickness",
}}


def _body_config(part):
    if (part or {}).get("section_type") in AQUEDUCT_TYPES:
        return (part.get("section") or {}).get("aqueduct_body")


def _body_summary(part):
    from 土石方计算.services.aqueduct_body import BODY_TEMPLATES, body_parameters
    from 土石方计算.services.aqueduct_body_presets import preset_display_name
    cfg = _body_config(part)
    template = BODY_TEMPLATES.get(cfg.get("template_id")) if isinstance(cfg, dict) else None
    if not template:
        return "施工图槽身（逐跨）", "请选择槽身预设"
    title = preset_display_name(cfg)
    try:
        p = body_parameters(template["id"], cfg.get("overrides"))
        wall, straight = p["Wall"], p["Straight"]
        bottom = p["BottomT"] if p["BottomOn"] else wall
        if part.get("section_type") == "aqueduct_rectangular":
            dimensions = f"净宽 {dimension_text(p['B'])} m · 内净高 {dimension_text(straight)} m"
        else:
            dimensions = (f"内半径 {dimension_text(p['R'])} m · 直段高 {dimension_text(straight)} m\n"
                          f"内净高 {dimension_text(p['R'] + straight)} m")
        dimensions += f"\n槽壁厚 {dimension_text(wall)} m · 槽底厚 {dimension_text(bottom)} m"
    except (KeyError, TypeError, ValueError):
        dimensions = "请核对槽身构造尺寸"
    return title, dimensions


class _BodyDrawingArea(QScrollArea):
    """Redraw the vector section at the requested size and scroll enlarged details."""

    def __init__(self, diagram):
        super().__init__()
        self.setFrameShape(QScrollArea.NoFrame)
        self.setAlignment(Qt.AlignCenter)
        self.scale_factor = 1.
        self.setWidget(diagram)

    def _size_drawing(self):
        if self.widget() is not None:
            self.widget().resize(self.maximumViewportSize() * self.scale_factor)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._size_drawing()

    def zoom(self, factor):
        self.scale_factor = min(4., max(.5, self.scale_factor * factor))
        self._size_drawing()

    def fit_to_window(self):
        self.scale_factor = 1.
        self._size_drawing()


class _BodyFrameAlignment(QWidget):
    synchronize = Signal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName("bodyFrameAlignment")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.summary = set_role(QLabel(), "warning")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        for label, target in (("按排架桩号同步布跨…", "body"), ("按槽身接缝设置排架…", "columns")):
            action = QPushButton(label)
            action.clicked.connect(lambda _, value=target: self.synchronize.emit(value))
            layout.addWidget(action)
        self.hide()

    def set_asset(self, part, format_station):
        from 土石方计算.services.aqueduct_body_supports import (
            body_frame_stations, body_joint_stations, body_support_stations, unmatched_support_stations,
        )
        missing, extra = unmatched_support_stations(part)
        self.setVisible(bool(missing or extra))
        if not missing and not extra:
            return
        layout = (part.get("section") or {}).get("aqueduct_frame_layout") or {}
        if layout.get("schema_version")==2:
            from 土石方计算.services.aqueduct_body_supports import layout_includes_end_supports
            expected = body_support_stations(part,include_ends=layout_includes_end_supports(part))
            count = len(expected)-len(missing)+len(extra)
            lines = [f"槽身支承位置（{len(expected)} 处）与当前逐墩布置（{count} 处）未对齐"]
        else:
            lines = [f"槽身跨界（{len(body_joint_stations(part))} 处）与当前排架柱位（{len(body_frame_stations(part))} 排）未对齐"]
        for label, stations in (("仅有接缝", missing), ("仅有排架", extra)):
            if stations:
                shown = "、".join(format_station(s) for s in stations[:3])
                lines.append(f"{label}  {shown}" + (f" 等 {len(stations)} 处" if len(stations) > 3 else ""))
        self.summary.setText("\n".join(lines))


_COMPLEX_FIELDS = {"retaining_wall_profile", "foundation_replacement_profile", "gabion_profile", "rockfill_profile", "floor_steps", "discrete_components", "fill_membrane_confirmed", "fill_membrane_mode", "source_review_confirmed"}


def _get_path(data, path, default=None):
    for key in path.split("."):
        if not isinstance(data, dict) or key not in data:
            return default
        data = data[key]
    return data


def _set_path(data, path, value):
    parts = path.split(".")
    for key in parts[:-1]:
        data = data.setdefault(key, {})
    if value is None:
        data.pop(parts[-1], None)
    else:
        data[parts[-1]] = copy.deepcopy(value)


def _net_field(path):
    return path.startswith("section.") and path.split(".")[-1] in _NET_FIELDS


def _field_label(path):
    enclosure_labels = {"top_thickness": "顶部包封厚度", "bottom_thickness": "底部包封厚度",
                        "left_thickness": "左侧包封厚度", "right_thickness": "右侧包封厚度"}
    if path.startswith("construction.encasement.") and path.rsplit(".", 1)[-1] in enclosure_labels:
        return enclosure_labels[path.rsplit(".", 1)[-1]] + "（m）"
    if path == "construction.foundation_replacement.side_slope":
        return "换填收坡 1:m"
    if path == "construction.foundation_replacement_width":
        return "石渣换填上宽（m）"
    key = path.split(".")[-1]
    prefix = "管床 · " if ".pipe_seat." in path and key != "support_angle" else ""
    name = _FIELD_NAMES.get(key, key)
    return prefix + name + ("（m）" if key in _FIELD_NAMES and "坡" not in name and "°" not in name and key != "pipe_count" and key not in _COMPLEX_FIELDS else "")


def _required_paths(scheme):
    required = set(scheme.get("required_fields", []))
    children = [*scheme.get("terrain_variants", {}).values(), *scheme.get("selectors", [])]
    for child in children:
        required.update(_required_paths(child))
    return required


def edit_discrete_components(parent, asset, station_prefix):
    import uuid
    from 土石方计算.services.section_scheme_bindings import format_station, parse_station

    dialog = QDialog(parent)
    dialog.setWindowTitle("支承、墩台与基础 · 按实际布置逐项设置")
    dialog.resize(1360, 720)
    layout = QVBoxLayout(dialog)
    guide = QLabel("每行是一处实际构件：纵向长度＝终点－起点，高度＝顶高程－底高程。桩号可填米数或 K0+180；高程填写绝对高程。\n只有勾选“基础挖槽”才计该处基础开挖和周边回填；选中该行后在下表填写四侧工作面及坡比。前侧为桩号减小方向，后侧为桩号增大方向。")
    guide.setWordWrap(True)
    layout.addWidget(guide)
    table = QTableWidget(0, 11)
    table.setHorizontalHeaderLabels(["构件名称", "类别", "材料", "等级", "起点桩号", "终点桩号", "横偏距 m", "横宽 m", "底高程 m", "顶高程 m", "基础挖槽"])
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
    layout.addWidget(table, 1)
    actions = QHBoxLayout()
    add = QPushButton("增加一处构件")
    remove = QPushButton("删除选中构件")
    actions.addWidget(add)
    actions.addWidget(remove)
    actions.addStretch()
    layout.addLayout(actions)
    details_title = QLabel("选中一个构件，设置该构件基础四侧的开挖参数")
    layout.addWidget(details_title)
    construction = QTableWidget(4, 3)
    construction.setHorizontalHeaderLabels(["方向", "工作面宽（m）", "开挖坡比（1:m）"])
    construction.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
    construction.setMaximumHeight(164)
    directions = (("left", "左侧"), ("right", "右侧"), ("front", "前侧（小桩号端）"), ("back", "后侧（大桩号端）"))
    for row, (_, name) in enumerate(directions):
        label = QTableWidgetItem(name)
        label.setFlags(Qt.ItemIsEnabled)
        construction.setItem(row, 0, label)
    layout.addWidget(construction)
    status = QLabel("未提供的构件保持缺项；不会自动补建墩台、镇墩或基础。")
    status.setWordWrap(True)
    layout.addWidget(status)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.button(QDialogButtonBox.Ok).setText("采用布置")
    buttons.button(QDialogButtonBox.Cancel).setText("取消")
    layout.addWidget(buttons)
    state = {"loading": False, "row": -1}
    def add_row(member=None):
        member = copy.deepcopy(member or {})
        member.setdefault("component_id", "member_" + uuid.uuid4().hex[:12])
        row = table.rowCount()
        table.insertRow(row)
        for column, key in ((0,"name"),(3,"grade"),(4,"station_start"),(5,"station_end"),(6,"offset"),(7,"width"),(8,"bottom_elevation"),(9,"top_elevation")):
            value = member.get(key, 0. if key == "offset" else "")
            text = format_station(value, station_prefix, fixed_precision=True) if value != "" and key.startswith("station_") else str(value)
            item = QTableWidgetItem(text)
            if column == 0:
                item.setData(Qt.UserRole, member)
            table.setItem(row, column, item)
        category = QComboBox()
        for label, key in (("支承","support"),("墩台","pier"),("基础","foundation"),("镇墩","anchor"),("拉杆","tie_rod")):
            category.addItem(label,key)
        category.setCurrentIndex(max(0,category.findData(member.get("scope_category","support"))))
        table.setCellWidget(row,1,category)
        materials = QComboBox()
        for label, key in (("混凝土","concrete"),("浆砌石","masonry"),("钢材","steel")):
            materials.addItem(label,key)
        materials.setCurrentIndex(max(0,materials.findData(member.get("material","concrete"))))
        table.setCellWidget(row,2,materials)
        check = QCheckBox("计挖填")
        check.setChecked(bool(member.get("excavate")))
        table.setCellWidget(row,10,check)
        table.selectRow(row)
    def show_details(row, *_):
        state["loading"] = True
        state["row"] = row
        member = table.item(row,0).data(Qt.UserRole) if row >= 0 and table.item(row,0) else {}
        values = {**asset.get("construction", {}), **member.get("construction", {})}
        for r,(side,_) in enumerate(directions):
            for c,prefix in ((1,"working_space_"),(2,"excavation_slope_")):
                value = values.get(prefix+side)
                construction.setItem(r,c,QTableWidgetItem("" if value is None else str(value)))
        state["loading"] = False
        details_title.setText(f"第 {row+1} 行构件的基础开挖参数（不挖槽时不计）" if row >= 0 else "请选择构件")
    def store_details(item):
        row = state["row"]
        if state["loading"] or row < 0 or item.column() == 0 or not table.item(row,0):
            return
        member = table.item(row,0).data(Qt.UserRole) or {}
        side = directions[item.row()][0]
        key = ("working_space_" if item.column() == 1 else "excavation_slope_") + side
        member.setdefault("construction", {})[key] = item.text().strip()
        table.item(row,0).setData(Qt.UserRole,member)
    table.currentCellChanged.connect(show_details)
    construction.itemChanged.connect(store_details)
    add.clicked.connect(lambda: add_row())
    remove.clicked.connect(lambda: table.removeRow(table.currentRow()) if table.currentRow() >= 0 else None)
    for member in asset.get("section",{}).get("discrete_components",[]):
        add_row(member)
    if table.rowCount() == 0:
        add_row()
    def save():
        members = []
        try:
            for row in range(table.rowCount()):
                member = copy.deepcopy(table.item(row,0).data(Qt.UserRole) or {})
                member["name"] = table.item(row,0).text().strip()
                if not member["name"]:
                    raise ValueError(f"第 {row+1} 行请填写构件名称。")
                member.update(scope_category=table.cellWidget(row,1).currentData(),
                              material=table.cellWidget(row,2).currentData(),
                              grade=table.item(row,3).text().strip(),excavate=table.cellWidget(row,10).isChecked())
                for column,key in ((4,"station_start"),(5,"station_end"),(6,"offset"),(7,"width"),(8,"bottom_elevation"),(9,"top_elevation")):
                    text = table.item(row,column).text().strip()
                    try:
                        value = parse_station(text, prefix=station_prefix) if key.startswith("station_") else float(text)
                        if not math.isfinite(value):
                            raise ValueError
                    except ValueError:
                        raise ValueError(f"第 {row+1} 行的「{table.horizontalHeaderItem(column).text()}」未填完整或无法识别。") from None
                    member[key] = value
                if not asset["station_start"] <= member["station_start"] < member["station_end"] <= asset["station_end"]:
                    raise ValueError(f"第 {row+1} 行桩号须递增并位于当前应用区段内。")
                if member["width"] <= 0 or member["top_elevation"] <= member["bottom_elevation"]:
                    raise ValueError(f"第 {row+1} 行横宽必须大于零，顶高程必须高于底高程。")
                if member["excavate"]:
                    values = {**asset.get("construction", {}), **member.get("construction", {})}
                    own = member.setdefault("construction", {})
                    for side, name in directions:
                        for prefix, label in (("working_space_","工作面宽"),("excavation_slope_","开挖坡比")):
                            key=prefix+side
                            try:
                                value=float(values.get(key))
                                if not math.isfinite(value) or value<0:raise ValueError
                            except (ValueError,TypeError):
                                table.selectRow(row)
                                raise ValueError(f"第 {row+1} 行基础挖槽须补齐{name}{label}（不小于零）。") from None
                            own[key]=value
                members.append(member)
            state["members"] = members
            dialog.accept()
        except ValueError as error:
            status.setText(str(error))
            status.setStyleSheet("color:#AC4537;")
    buttons.accepted.connect(save)
    buttons.rejected.connect(dialog.reject)
    if dialog.exec() == QDialog.Accepted:
        return state.get("members")
    return None


def edit_section_profile(parent, asset, path):
    from 土石方计算.services.section_scheme_components import validate_scheme_profile, apply_scheme_profiles
    from 土石方计算.services.section_geometry import section_structure, structure_mapping, add_foundation_materials
    from shapely.geometry import mapping, LineString
    field = path.split(".")[-1]
    floor_mode = field == "floor_steps"
    value = _get_path(asset, path) or {}
    if isinstance(value, list):
        value = {"points": value}
    dialog = QDialog(parent)
    dialog.setWindowTitle(_field_label(path) + " · 按设计轮廓逐点输入")
    dialog.resize(1060, 650)
    layout = QVBoxLayout(dialog)
    guide = QLabel("单位均为米。横偏距：结构中心线为 0，左负右正。" +
        ("相对高程：当前结构、管座及垫层的最底面为 0。\n从左到右填写不闭合的槽底折线，同一横偏距可重复形成竖直台阶；不得穿入材料。" if floor_mode else
         "相对高程：当前净空内底为 0，向上为正。\n按顺时针或逆时针顺序填写顶点，程序自动闭合。原图未确定的建基位置须采用本工程设计值。") +
        ("\n只计石笼填石体积；网箱及连接件本轮未计。" if field == "gabion_profile" else ""))
    guide.setWordWrap(True)
    layout.addWidget(guide)
    material_row = QHBoxLayout()
    material_row.addWidget(QLabel("材料"))
    material = QComboBox()
    material.addItem("浆砌石", "masonry")
    material.addItem("混凝土", "concrete")
    material.addItem("石笼填石", "rockfill")
    default_material = "masonry" if field == "retaining_wall_profile" else "rockfill" if field in {"gabion_profile", "rockfill_profile"} else "concrete"
    material.setCurrentIndex(max(0, material.findData(value.get("material", default_material))))
    material_row.addWidget(material)
    material_row.addWidget(QLabel("材料等级"))
    grade = QLineEdit(str(value.get("grade") or ""))
    grade.setPlaceholderText("按本工程设计填写；缺失不猜测")
    material_row.addWidget(grade)
    material_widget = QWidget()
    material_widget.setLayout(material_row)
    material_widget.setVisible(not floor_mode)
    layout.addWidget(material_widget)
    split = QSplitter()
    layout.addWidget(split, 1)
    table_side = QWidget()
    table_layout = QVBoxLayout(table_side)
    table_layout.setContentsMargins(0, 0, 8, 0)
    points = value.get("points", [])
    table = QTableWidget(max(2 if floor_mode else 3, len(points)), 2)
    table.setHorizontalHeaderLabels(["横偏距（m）", "相对基础底高程（m）" if floor_mode else "相对内底高程（m）"])
    table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
    for row, point in enumerate(points):
        for column, coordinate in enumerate(point):
            table.setItem(row, column, QTableWidgetItem(f"{coordinate:g}"))
    table_layout.addWidget(table, 1)
    row_buttons = QHBoxLayout()
    add = QPushButton("增加顶点")
    add.clicked.connect(lambda: table.insertRow(table.rowCount()))
    remove = QPushButton("删除选中顶点")
    remove.clicked.connect(lambda: table.removeRow(table.currentRow()) if table.currentRow() >= 0 else None)
    row_buttons.addWidget(add)
    row_buttons.addWidget(remove)
    table_layout.addLayout(row_buttons)
    split.addWidget(table_side)
    view = SectionSchemeView()
    split.addWidget(view)
    split.setSizes([360, 650])
    status = QLabel("请先填写至少三个顶点；轮廓会实时显示。")
    status.setWordWrap(True)
    layout.addWidget(status)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.button(QDialogButtonBox.Ok).setText("采用轮廓")
    buttons.button(QDialogButtonBox.Cancel).setText("取消")
    layout.addWidget(buttons)
    state = {}
    def check():
        state.clear()
        try:
            coordinates = []
            for row in range(table.rowCount()):
                values = [table.item(row, c).text().strip() if table.item(row, c) else "" for c in range(2)]
                if not any(values):
                    continue
                if not all(values):
                    raise ValueError(f"第 {row+1} 点尚有空值，请把两列坐标补齐。")
                try:
                    coordinates.append([float(v) for v in values])
                except ValueError:
                    raise ValueError(f"第 {row+1} 点请填写数字，单位为米。") from None
            if floor_mode:
                if len(coordinates) < 2 or any(not math.isfinite(v) for p in coordinates for v in p):
                    raise ValueError("槽底折线至少需要两个有限数值顶点。")
                if any(b[0] < a[0] for a,b in zip(coordinates[:-1],coordinates[1:])):
                    raise ValueError("请从左到右填写，横偏距不得倒序。")
                polygon = LineString(coordinates)
                if not polygon.is_simple or polygon.length <= 1e-8:
                    raise ValueError("槽底折线自交或长度为零，请核对顶点顺序。")
                spec = {"points": coordinates, "reference": "foundation_bottom"}
            else:
                spec, polygon = validate_scheme_profile({"points": coordinates, "reference": "inner_invert",
                    "material": material.currentData(), "grade": grade.text().strip(), "name": _field_label(path)}, field=field)
            clean = copy.deepcopy(asset)
            for key in ("retaining_wall_profile", "foundation_replacement_profile", "gabion_profile", "rockfill_profile"):
                clean.setdefault("section", {}).pop(key, None)
            try:
                base = section_structure(clean, elevation=0.)
            except ValueError:
                base = None
            if base is not None:
                if floor_mode:
                    from 土石方计算.services.section_geometry import construction_floor_steps
                    structure = add_foundation_materials(base, asset.get("construction", {}))
                    line = construction_floor_steps({**asset.get("construction", {}), "floor_steps": spec}, structure)
                    if LineString(line).intersection(structure["occupancy"].buffer(-1e-8)).length > 1e-7:
                        raise ValueError("槽底折线穿入结构或材料，请将该处台阶降到材料底部以下。")
                else:
                    proposed = copy.deepcopy(asset)
                    _set_path(proposed, path, spec)
                    structure = apply_scheme_profiles(base, proposed, 0.)
                record = {"station": 0., "design_elevation": 0., "structure_geometry": structure_mapping(structure)}
            else:
                record = ({"station": 0., "design_elevation": 0.} if floor_mode else
                    {"station": 0., "design_elevation": 0., "structure_geometry": {"component_regions": {
                        spec["component_id"]: {**spec, "geometry": mapping(polygon)}}}})
            view.set_section(record)
            if floor_mode:
                view._line(line if base is not None else coordinates, "#258C81", 2.)
                view._finish()
            state["profile"] = {k: v for k, v in spec.items() if k not in {"component_id", "unit", "occupies_space"}}
            status.setText((f"折线有效 · 长度 {polygon.length:.3f} m。" if floor_mode else f"轮廓有效 · 面积 {polygon.area:.3f} m²。") + ("已核对当前结构占位。" if base is not None else "当前主体参数未齐；应用时还需核对材料占位。"))
            buttons.button(QDialogButtonBox.Ok).setEnabled(True)
        except ValueError as error:
            status.setText(str(error))
            buttons.button(QDialogButtonBox.Ok).setEnabled(False)
    table.itemChanged.connect(lambda _: check())
    material.currentIndexChanged.connect(lambda _: check())
    grade.textChanged.connect(lambda _: check())
    remove.clicked.connect(check)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    check()
    if dialog.exec() == QDialog.Accepted:
        return state.get("profile")
    return None


class ConstructionParameterForm:
    def _candidate_asset(self):
        if self._record is not None and self._record.get("effective_asset"):
            try:
                station = self._parse(self.station_edit.text())
                if abs(float(self._record["station"]) - station) < 1e-8:
                    effective = copy.deepcopy(self._current_part() or {})
                    computed = self._record["effective_asset"]
                    for root in ("section", "construction"):
                        for key, value in computed.get(root, {}).items():
                            if key not in {"discrete_components", "quantity_rules"}:
                                effective.setdefault(root, {})[key] = copy.deepcopy(value)
                    for path, value in self._overrides.items():
                        if value is not None:
                            _set_path(effective, path, value)
                    return effective
            except (ValueError, KeyError, TypeError):
                pass
        part = copy.deepcopy(self._current_part() or {})
        if self._editing_current_structure() and self._preview_candidate and part:
            from 土石方计算.services.section_scheme_bindings import draft_current_section_parameters
            return draft_current_section_parameters(part, self._overrides)[0]
        if self._preview_candidate:
            try:
                from 土石方计算.services.section_scheme_bindings import preview_scheme_application
                asset = self._asset()
                start, end = self._ranges()[0]
                report = preview_scheme_application(self.updated_inputs, route_id=asset["route_id"],
                    asset_id=asset["asset_id"], scheme=self._parameter_scheme(), station_start=start,
                    station_end=end, overrides=self._overrides)
                if report.get("valid") and report.get("affected_parts"):
                    station = self._parse(self.station_edit.text())
                    parts = report["affected_parts"]
                    return copy.deepcopy(next((p for p in parts if p["station_start"] <= station <= p["station_end"]), parts[0]))
            except (ValueError, TypeError, KeyError):
                pass
            scheme = self._parameter_scheme() or {}
            if part and part.get("section_type") in scheme.get("section_types", ()):
                from 土石方计算.services.section_scheme_bindings import draft_section_scheme_fields
                try:
                    return draft_section_scheme_fields(part, scheme, self._overrides)[0]
                except (ValueError, TypeError, KeyError):
                    pass
        for path, value in self._overrides.items():
            if value is not None:
                _set_path(part, path, value)
        return part

    def _parameter_scale(self, path):
        if path == "section.nominal_diameter_m":
            return 1000
        if path == "section.wall_thickness" and (self._asset() or {}).get("section_type") in {
                "circular_culvert", "circular_siphon", "circular_channel"}:
            return 1000
        return 1

    def _parameter_text(self, path, value):
        if value is None:
            return ""
        if (self._current_part() or {}).get("section_type") in AQUEDUCT_TYPES:
            return dimension_text(value * self._parameter_scale(path))
        return f"{value * 1000:.12g}" if self._parameter_scale(path) == 1000 else f"{value:g}"

    def _parameter_label(self, path):
        if (self._current_part() or {}).get("section_type") in AQUEDUCT_TYPES:
            body_labels = {"section.wall_thickness": "槽壁厚", "section.base_thickness": "槽底厚",
                           "section.wall_thickness_left": "左槽壁厚", "section.wall_thickness_right": "右槽壁厚"}
            if path in body_labels:
                return body_labels[path] + "（m）"
        label = _field_label(path)
        return label.replace("（m）", "（mm）") if self._parameter_scale(path) == 1000 else label

    def _adopted_body_details(self, asset, local_fields):
        from 土石方计算.services.aqueduct_body import BODY_TEMPLATES, format_body_spans
        from 土石方计算.services.aqueduct_body_hydraulics import aqueduct_hydraulic_inputs, aqueduct_hydraulic_status
        from 土石方计算.services.aqueduct_body_takeoff import preview_body_range

        panel = QWidget()
        panel.setObjectName("adoptedBodyDetails")
        panel.setProperty("bodyRange", [asset["station_start"], asset["station_end"]])
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(6)
        overview = QGroupBox("槽身概况")
        info = QVBoxLayout(overview)
        cfg = _body_config(asset) or {}
        title, dimensions = _body_summary(asset)
        specification = set_role(QLabel(title), "cardTitle")
        specification.setWordWrap(True)
        specification.setToolTip(BODY_TEMPLATES.get(cfg.get("template_id"), {}).get("name", ""))
        info.addWidget(specification)
        main_sizes = QLabel(dimensions)
        main_sizes.setWordWrap(True)
        info.addWidget(main_sizes)
        grade = cfg.get("material_grade") or asset.get("section", {}).get("material_grade")
        if grade:
            info.addWidget(QLabel("槽身混凝土  " + str(grade)))
        hydraulics = cfg.get("hydraulics")
        if hydraulics is None:
            hydraulics = aqueduct_hydraulic_inputs(asset)
        conditions = [f"{label}{hydraulics[key]:g}{unit}" for key, label, unit in (
            ("Q", "Q ", " m³/s"), ("n", "n ", ""), ("slope_inv", "水力坡降 1/", ""))
            if isinstance(hydraulics.get(key), (int, float))]
        if conditions:
            text = set_role(QLabel(" · ".join(conditions)), "subtitle")
            text.setWordWrap(True)
            info.addWidget(text)
        state, label = aqueduct_hydraulic_status(cfg)
        badge = set_role(QLabel(label), {"passed": "success", "manual": "chip", "capacity": "danger"}.get(state, "warning"))
        badge.setToolTip(str(cfg.get("hydraulic_refresh_error") or cfg.get("hydraulic_refresh_note") or label))
        info.addWidget(badge, 0, Qt.AlignLeft)
        layout.addWidget(overview)

        quantities = QGroupBox("布跨与混凝土汇总")
        totals = QVBoxLayout(quantities)
        try:
            result = preview_body_range(asset)
            # A split section takes only its share of the original physical spans.
            spans = result["spans"]
            if cfg.get("inlet_inset_m") or cfg.get("outlet_inset_m"):
                offset = float(asset.get("station_offset", 0.))
                extent = QLabel(f"槽身 {self._format(cfg['station_start'] + offset)} ～ "
                                f"{self._format(cfg['station_end'] + offset)}")
                extent.setWordWrap(True)
                totals.addWidget(extent)
            span_text = format_body_spans([row["span"] for row in spans])
            distribution = QLabel()
            distribution.setText(distribution.fontMetrics().elidedText(span_text + " m", Qt.ElideRight, 206))
            distribution.setToolTip(span_text + " m")
            totals.addWidget(distribution)
            volume = QLabel(f"本段 {len(spans)} 跨合计  {result['total_m3']:.3f} m³")
            volume.setObjectName("bodyTotalVolume")
            totals.addWidget(set_role(volume, "cardTitle"))
            for key, label in (("shell_m3", "槽壳"), ("ribs_m3", "端肋"),
                               ("haunches_m3", "加腋"), ("ties_m3", "拉杆")):
                totals.addWidget(QLabel(f"{label}   {result[key]:.3f} m³"))
        except (KeyError, TypeError, ValueError) as error:
            detail = set_role(QLabel(str(error)), "warning")
            detail.setWordWrap(True)
            totals.addWidget(detail)
        layout.addWidget(quantities)
        alignment = _BodyFrameAlignment()
        alignment.synchronize.connect(self._sync_body_and_frames)
        layout.addWidget(alignment)
        if local_fields.layout().rowCount():
            toggle = QToolButton()
            toggle.setObjectName("localEarthworkToggle")
            toggle.setText("局部土方施工参数")
            toggle.setCheckable(True)
            toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            toggle.setArrowType(Qt.RightArrow)
            layout.addWidget(toggle)
            actions = QHBoxLayout()
            for name, title, action in (("discardLocalEarthwork", "放弃", self.discard_pending_draft),
                                        ("applyLocalEarthwork", "应用局部参数", self._apply)):
                button = QPushButton(title)
                button.setObjectName(name)
                button.setEnabled(False)
                if name == "applyLocalEarthwork":
                    button.setShortcut(QKeySequence("Ctrl+Return"))
                button.clicked.connect(action)
                actions.addWidget(button)
            local_fields.layout().addRow(actions)
            local_fields.setObjectName("localEarthworkFields")
            toggle.toggled.connect(local_fields.setVisible)
            toggle.toggled.connect(lambda opened: toggle.setArrowType(Qt.DownArrow if opened else Qt.RightArrow))
            layout.addWidget(local_fields)
            local_fields.hide()
        else:
            local_fields.deleteLater()
        layout.addStretch(1)
        return panel

    def _load_parameters(self, *, extra_fields=None):
        group = self._asset() or {}
        self._parameter_owner = (group.get("route_id"), group.get("asset_id"),
                                 self.selected_asset_id(), self.station_edit.text())
        self._building = True
        asset = self._candidate_asset()
        scheme = self._parameter_scheme() or {}
        required_paths = _required_paths(scheme)
        if self._inline_parameters:
            required_paths.update(path for path in asset.get("missing_fields", []) if isinstance(path, str)
                                  and path.startswith(("section.", "construction.")))
        values = {}
        for root in ("section", "construction"):
            for key, value in asset.get(root, {}).items():
                if key in _FIELD_NAMES and isinstance(value, (int, float)) and not isinstance(value, bool):
                    values[root + "." + key] = value
        for path, value in scheme.get("fields", {}).items():
            actual = _get_path(asset, path, value)
            if isinstance(actual, (int, float)) and not isinstance(actual, bool) and path.split(".")[-1] in _FIELD_NAMES:
                values[path] = actual
        for path in required_paths:
            if isinstance(path, str) and path.split(".")[-1] in _FIELD_NAMES and path.split(".")[-1] not in _COMPLEX_FIELDS:
                values.setdefault(path, _get_path(asset, path))
        for path, value in (extra_fields or {}).items():
            if isinstance(path, str) and path.startswith(("section.", "construction.")) and path.split(".")[-1] in _FIELD_NAMES:
                values.setdefault(path, value)
        pipes = (asset.get("section") or {}).get("pipes") or []
        if asset.get("section_type") == "circular_culvert" and pipes:
            for key in ("nominal_diameter_m", "wall_thickness"):
                path = "section." + key
                if len(pipes) == 1:
                    if pipes[0].get(key) is not None:
                        values[path] = pipes[0][key]
                else:
                    values.pop(path, None)
        topsoil_path = "construction." + TOPSOIL_STRIPPING_THICKNESS_KEY
        if topsoil_stripping_applicable(asset):
            values.setdefault(topsoil_path, DEFAULT_TOPSOIL_STRIPPING_THICKNESS_M)
        else:
            values.pop(topsoil_path, None)
        if asset.get("section_type") in {"u_channel", "aqueduct_u"}:
            # U-channel width is derived from radius, arc/wall angles and height.
            # A legacy rectangular width may remain in source data but has no
            # effect on this geometry, so it must not look like an editable size.
            values.pop("section.inner_width", None)
        parametric_body = _body_config(asset) is not None
        if parametric_body:
            for path in _ORDINARY_BODY_FIELDS:
                values.pop(path, None)
        elif asset.get("section_type") == "aqueduct_u":
            for path in ("section.inner_radius", "section.inner_height"):
                if values.setdefault(path, None) is None:
                    required_paths.add(path)
        from .field_applicability import field_applies
        construction = asset.get("construction") or {}
        target_mode = construction.get("target_mode")
        if asset.get("section_type") in {"rectangular_culvert", "arch_culvert", "circular_culvert"}:
            target_mode = target_mode or "restore_terrain"
        values = {path: value for path, value in values.items() if field_applies(
            path, asset.get("section_type"), target_mode, construction.get("excavation_layer_mode"))}
        widget = QWidget()
        form = QFormLayout(widget)
        if asset.get("section_type") == "circular_culvert" and len(pipes) > 1:
            form.addRow(QLabel("多管圆涵的管径和壁厚可在高级构造中逐管修改。" if getattr(self, "_workbench_navigation", False) else "多管圆涵的管径和壁厚可在结构参数中逐管修改。"))
        form.setContentsMargins(3, 8, 3, 8)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self._parameter_edits = {}
        self._replacement_rows = {}
        self._shared_dimensions = []
        self._parameter_actions = {"section.source_review_confirmed": self.source_review}
        from 土石方计算.services.section_scheme_catalog import drawing_workspace_dimension, encasement_uniform_dimension
        from 土石方计算.services.replacement_geometry import replacement_geometry_paths
        part = self._current_part() or {}
        enclosure = (asset.get("construction") or {}).get("encasement") or {}
        uniform_encasement = encasement_uniform_dimension(scheme)
        if uniform_encasement:
            for key in ("left_thickness", "right_thickness"):
                if enclosure.get(key) is not None:
                    values["construction.encasement." + key] = enclosure[key]
        linked = replacement_geometry_paths(scheme) if part.get("section_type") in scheme.get("section_types", ()) else ()
        if linked:
            from 土石方计算.services.section_scheme_bindings import draft_section_scheme_fields
            replacement_source, _ = draft_section_scheme_fields(part, scheme, self._overrides)
            initial_overrides = self._overrides.copy()
            for path in linked:
                values[path] = _get_path(replacement_source, path)
        self._parameter_baseline = copy.deepcopy(values)
        manual = any(_net_field(path) and value is not None for path, value in self._overrides.items())
        binding = asset.get("section_scheme_binding", {})
        manual = manual or any(_net_field(path) for path in binding.get("overrides", {}))
        if self._editing_current_structure() and not scheme:
            manual = manual or any(_net_field(path) for path in asset.get("drawing_user_overrides", {}))
        self.net_override.setChecked(manual)
        self.net_restore.setEnabled(not self._inline_parameters or manual)
        compact = getattr(self, "_workbench_navigation", False)
        detail_rows = []
        detail_keys = {
            "foundation_replacement_thickness", "foundation_replacement_width",
            "overburden_thickness", "shotcrete_thickness", "bedding_extension",
            "top_thickness", "side_thickness", "bottom_thickness",
        }
        frequently_edited = (
            "working_space_left", "working_space_right", "excavation_slope_left", "excavation_slope_right",
            "bank_top_width_left", "bank_top_width_right", "bank_slope_left", "bank_slope_right", "bedding_thickness",
        )
        priority = {"construction." + key: index for index, key in enumerate(frequently_edited)}
        if asset.get("section_type") in AQUEDUCT_TYPES and not parametric_body:
            priority = {f"section.{key}": i for i, key in enumerate(
                ("base_thickness", "wall_thickness", "wall_thickness_left", "wall_thickness_right",
                 "inner_radius", "inner_width", "inner_height"))}
            detail_keys.update(frequently_edited)
        tunnel = str(asset.get("section_type")).endswith("_tunnel")
        self.advanced_parameters_button.setText("洞身支护与附属分项…" if tunnel else "高级构造与分层开挖…")
        if tunnel:
            options = asset.get("source_tunnel_lining_options") or {}
            selected = (asset.get("section") or {}).get("rock_class")
            rock_choice = QComboBox()
            rock_choice.addItem("选择围岩类别", None)
            for rock in dict.fromkeys([*options, *([selected] if selected else [])] or ["Ⅰ类", "Ⅱ类", "Ⅲ类", "Ⅳ类", "Ⅴ类", "Ⅵ类"]):
                rock_choice.addItem(rock, rock)
            rock_choice.setCurrentIndex(max(0, rock_choice.findData(selected)))
            def select_rock(index):
                rock = rock_choice.itemData(index)
                if rock is None:
                    return
                self._choice_changed("section.rock_class", rock)
                for field, source_key in (("lining_thickness", "t"), ("base_thickness", "t0")):
                    value = options.get(rock, {}).get(source_key)
                    edit = self._parameter_edits.get("section." + field)
                    if value is not None and edit is not None:
                        edit.setText(str(value))
                        self._parameter_changed("section." + field)
            rock_choice.activated.connect(select_rock)
            form.addRow("围岩类别 / 水面线二衬方案", rock_choice)
            self._parameter_actions["section.rock_class"] = rock_choice
            tunnel_optional = {"section.shotcrete_thickness", "construction.excavation_clearance"}
            keys = ("lining_thickness", "shotcrete_thickness") if asset.get("section_type") == "circular_tunnel" else (
                "lining_thickness", "base_thickness", "shotcrete_thickness")
            for key in keys:
                values.setdefault("section." + key, (asset.get("section") or {}).get(key))
            values.setdefault("construction.excavation_clearance", (asset.get("construction") or {}).get("excavation_clearance"))
            detail_keys.discard("shotcrete_thickness")
            priority = {path: index for index, path in enumerate((
                "section.rock_class", "construction.rock_class", "section.lining_thickness",
                "section.shotcrete_thickness", "section.base_thickness",
                "construction.excavation_clearance"))}
        else:
            tunnel_optional = set()
        group_titles = ("结构尺寸", "洞身与开挖" if tunnel else "开挖与边坡", "垫层与填筑", "附属构造")
        def field_group(path):
            if path.startswith("section."):
                return 0
            if any(name in path for name in ("excavation", "working_space", "overburden", "bedrock")):
                return 1
            if any(name in path for name in ("bedding", "bank_", "backfill")):
                return 2
            return 3

        grouped_form = compact and asset.get("kind") in {"open_channel", "culvert", "tunnel"}
        def display_order(pair):
            path = pair[0]
            if compact:
                return (field_group(path) if grouped_form else 0, priority.get(path, len(priority)), path)
            return (not _net_field(path), path)
        previous_group = None
        for path, value in sorted(values.items(), key=display_order):
            group = field_group(path)
            visible_field = (path in required_paths or path.split(".")[-1] not in detail_keys) and (not _net_field(path) or manual)
            if grouped_form and group != previous_group and visible_field:
                heading = QLabel(group_titles[group])
                heading.setStyleSheet("background:#EEF2F5;color:#405568;padding:3px 6px;font-weight:600")
                form.addRow(heading)
                previous_group = group
            if path in linked:
                from .replacement_parameters import ReplacementDimension
                control = ReplacementDimension(path, replacement_source, scheme=scheme)
                self._replacement_rows[path] = control
                self._parameter_edits[path] = control.edit
                control.edit.setProperty("parameter_path", path)
                control.edit.installEventFilter(self)
                control.changed.connect(lambda p=path: self._replacement_changed(p, initial_overrides))
                form.addRow(_field_label(path), control)
                continue
            text = self._parameter_text(path, value)
            if path == topsoil_path and value == DEFAULT_TOPSOIL_STRIPPING_THICKNESS_M:
                text = f"{value:.2f}"
            edit = QLineEdit(text)
            edit.setPlaceholderText("待补充")
            edit.setProperty("parameter_path", path)
            edit.installEventFilter(self)
            net = _net_field(path)
            edit.setEnabled(not net or manual)
            edit.setToolTip("水面线来源；勾选手动调整后可覆盖" if net else "修改后先预览，点击应用才写入当前区段")
            if path == topsoil_path:
                edit.setToolTip("按应用桩段计量，填 0 表示该段无表土剥离。")
            self._parameter_edits[path] = edit
            label = self._parameter_label(path)
            if compact:
                from .field_applicability import parameter_badge
                if tunnel and value in (None, "") and path not in required_paths and (
                        path in tunnel_optional or path == "section.base_thickness"):
                    badge, color = "可选", "#687582"
                else:
                    badge, color = parameter_badge(asset, path, value, hydraulic=net)
                caption = QLabel(label + "  " + badge)
                caption.setToolTip(str((asset.get("parameter_sources") or {}).get(path) or badge))
                caption.setStyleSheet(f"color: {color}")
                label = caption
            if (compact and path not in required_paths and path.split(".")[-1] in detail_keys
                    and not (uniform_encasement and path.startswith("construction.encasement."))):
                detail_rows.append((label, edit))
            else:
                form.addRow(label, edit)
            if compact and net:
                form.setRowVisible(edit, manual or path in required_paths and value is None)
            if path == "section.nominal_diameter_m":
                from .pipe_section_form import watch_nominal_mm
                form.addRow(watch_nominal_mm(edit))
            edit.textEdited.connect(lambda _, p=path: self._parameter_changed(p))
        from .parameter_form import DrawingSharedDimension
        grouped = (
            (drawing_workspace_dimension(scheme), ["construction.working_space_left", "construction.working_space_right"],
             "每侧工作面 b（m）", "分别设置左右工作面"),
            (uniform_encasement, ["construction.encasement." + key for key in (
             "side_thickness", "top_thickness", "bottom_thickness", "left_thickness", "right_thickness")],
             "四面包封厚度 b1（m）", "分别设置包封厚度"),
        )
        for symbol, paths, label, split_label in grouped:
            fields = [self._parameter_edits[p] for p in paths if p in self._parameter_edits]
            if symbol and len(fields) > 1:
                control = DrawingSharedDimension(form, fields, fields, label, split_label)
                self._shared_dimensions.append(control)
                control.value.setProperty("parameter_path", fields[0].property("parameter_path"))
                control.value.installEventFilter(self)
                control.value.textChanged.connect(lambda _, group=paths: self._shared_dimension_changed(group))
                control.separate.toggled.connect(lambda split, group=paths: None if split else self._shared_dimension_changed(group))
        for path in ("section.retaining_wall_profile", "section.foundation_replacement_profile", "section.gabion_profile", "section.rockfill_profile", "construction.floor_steps"):
            if path in required_paths or _get_path(asset, path) is not None:
                value = _get_path(asset, path)
                points = value.get("points", []) if isinstance(value, dict) else value or []
                button = QPushButton(f"编辑轮廓（{len(points)} 个点）" if points else "补充轮廓坐标…")
                button.clicked.connect(lambda _, p=path: self._edit_profile(p))
                self._parameter_actions[path] = button
                form.addRow(_field_label(path), button)
        if not parametric_body and ("section.discrete_components" in required_paths or asset.get("section", {}).get("discrete_components")):
            button = QPushButton("编辑构件与基础布置…")
            button.clicked.connect(self._edit_discrete_components)
            self._parameter_actions["section.discrete_components"] = button
            form.addRow("墩、支承、基础", button)
        if "section.fill_membrane_confirmed" in required_paths:
            choice = QComboBox()
            choice.addItem("待核定全填段防渗做法", None)
            choice.addItem("全填段设置防渗膜", "with_membrane")
            choice.addItem("全填段不设防渗膜", "without_membrane")
            choice.setCurrentIndex(max(0, choice.findData(_get_path(asset, "section.fill_membrane_mode"))))
            choice.setToolTip("只在地形自动判为全填时采用；填挖形式仍由实际地形决定。")
            choice.currentIndexChanged.connect(lambda _: self._choice_changed("section.fill_membrane_mode", choice.currentData()))
            form.addRow("全填段防渗", choice)
            self._parameter_actions["section.fill_membrane_mode"] = choice
            check = QCheckBox("已核定本工程全填段的防渗做法")
            check.setChecked(_get_path(asset, "section.fill_membrane_confirmed") is True)
            check.setToolTip("原图全填防渗层须按本工程设计核定；仅显式勾选才记录确认。")
            check.toggled.connect(lambda checked: self._confirmation_changed("section.fill_membrane_confirmed", checked))
            form.addRow(check)
            self._parameter_actions["section.fill_membrane_confirmed"] = check
        if not values and not parametric_body:
            form.addRow(QLabel("选中工程对象后显示实际参数。"))
        self._extra_parameters = None
        if compact and asset.get("kind") in {"open_channel", "culvert"}:
            managed = {field.property("parameter_path") for control in self._shared_dimensions for field in control.fields}
            pairs = [(path, path[:-4] + "right") for path in self._parameter_edits
                     if path.endswith("_left") and path[:-4] + "right" in self._parameter_edits
                     and path not in managed and (path[:-4] + "right") not in managed]
            if pairs:
                symmetric = QCheckBox("左右对称")
                symmetric.setChecked(all(self._parameter_edits[a].text() == self._parameter_edits[b].text() for a, b in pairs))
                form.insertRow(0, symmetric)
                def mirror(text, dest):
                    if symmetric.isChecked():
                        self._parameter_edits[dest].setText(text)
                        self._parameter_changed(dest)
                for left, right in pairs:
                    self._parameter_edits[left].textEdited.connect(lambda text, dest=right: mirror(text, dest))
                    self._parameter_edits[right].textEdited.connect(lambda text, dest=left: mirror(text, dest))
                def show_pairs(enabled, *, copy_values=True):
                    for left, right in pairs:
                        left_edit, right_edit = self._parameter_edits[left], self._parameter_edits[right]
                        if enabled and copy_values:
                            mirror(left_edit.text(), right)
                        if form.getWidgetPosition(right_edit)[0] >= 0:
                            form.setRowVisible(right_edit, not enabled)
                            label = form.labelForField(left_edit)
                            if isinstance(label, QLabel):
                                if label.property("pairedLabel") is None:
                                    label.setProperty("pairedLabel", label.text())
                                title = label.property("pairedLabel")
                                label.setText(title.replace("左侧", "每侧").replace("左", "") if enabled else title)
                symmetric.toggled.connect(show_pairs)
                show_pairs(symmetric.isChecked(), copy_values=False)
        if compact:
            net_dimensions = [(path, value) for path, value in values.items() if _net_field(path)]
            self.net_summary.setText(" · ".join(self._parameter_label(path) + " " + self._parameter_text(path, value)
                                                 for path, value in net_dimensions if value is not None))
            self.net_summary.setVisible(bool(self.net_summary.text()))
            self.net_override.setVisible(bool(net_dimensions))
            self.net_restore.setVisible(manual)
            if detail_rows and parametric_body:
                for label, field in detail_rows:
                    form.addRow(label, field)
            elif detail_rows:
                more = self._extra_parameters = QToolButton()
                more.setText("其他构造参数")
                more.setCheckable(True)
                more.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
                form.addRow(more)
                for label, field in detail_rows:
                    form.addRow(label, field)
                def show_details(opened):
                    more.setArrowType(Qt.DownArrow if opened else Qt.RightArrow)
                    for _, field in detail_rows:
                        form.setRowVisible(field, opened)
                more.toggled.connect(show_details)
                show_details(False)
        if parametric_body:
            widget = self._adopted_body_details(asset, widget)
            self.net_summary.hide()
            self.net_restore.hide()
            self.net_override.hide()
        elif not compact:
            self.net_summary.hide()
            self.net_restore.show()
            self.net_override.show()
            self.parameter_heading.setText("当前区段参数")
        old = self.parameter_scroll.takeWidget()
        self.parameter_scroll.setWidget(widget)
        if old:
            old.deleteLater()
        self._building = False
        if self._replacement_rows:
            self._refresh_replacement_rows(replacement_source, scheme)
        self._update_aqueduct_component_ui()

    def _refresh_replacement_rows(self, source, scheme):
        from 土石方计算.services.replacement_geometry import derived_replacement_fields
        values = derived_replacement_fields(source, scheme, self._overrides)
        for path, control in self._replacement_rows.items():
            control.refresh(values.get(path), source)

    def _replacement_changed(self, path, original):
        if self._building:
            return
        from 土石方计算.services.replacement_geometry import WIDTH, WIDTH_ALIAS
        for key in ((path, WIDTH_ALIAS) if path == WIDTH else (path,)):
            if key in original:
                self._overrides[key] = original[key]
            else:
                self._overrides.pop(key, None)
        try:
            self._overrides.update(self._replacement_rows[path].changes())
        except ValueError:
            pass
        self._preview_candidate = True
        self._update_impact()
        self._schedule_preview()
        self._notify_draft_changed()

    def _shared_dimension_changed(self, paths):
        if self._building:
            return
        present = [path for path in paths if path in self._parameter_edits]
        for path in present:
            try:
                value = float(self._parameter_edits[path].text())
            except ValueError:
                continue
            if math.isfinite(value) and value >= 0:
                self._overrides[path] = value
        self._parameter_changed(present[0])

    def _confirmation_changed(self, path, checked):
        if not self._building:
            self._overrides[path] = bool(checked)
            self._preview_candidate = True
            self._update_impact()
            self._schedule_preview()
            self._notify_draft_changed()

    def _choice_changed(self, path, value):
        if not self._building:
            self._overrides[path] = value
            self._preview_candidate = True
            self._update_impact()
            self._schedule_preview()
            self._notify_draft_changed()

    def _edit_discrete_components(self, *, actual=False):
        """Place actual supports/foundations with engineering fields and chainages."""
        asset = copy.deepcopy(self._current_part() or {}) if actual else self._candidate_asset()
        if actual and (self._aqueduct_component_kind() == "body"
                       or asset.get("section_type") not in {"aqueduct_u", "aqueduct_rectangular"}):
            return
        members = edit_discrete_components(self, asset, self._prefix())
        if members is None:
            return
        if actual:
            updated = copy.deepcopy(asset)
            updated.setdefault("section", {})["discrete_components"] = members
            self._commit_aqueduct_part(asset, updated, self._aqueduct_component_kind(),
                "当前渡槽区段构件清单已更新，正式工程量需重新计算；自动布置构件若改动须重新生成。")
            return
        self._adopt_component_parameter("section.discrete_components", members)

    def _edit_profile(self, path):
        profile = edit_section_profile(self, self._candidate_asset(), path)
        if profile is not None:
            self._adopt_component_parameter(path, profile)

    def _adopt_component_parameter(self, path, value):
        self._overrides[path] = value
        self._preview_candidate = True
        self._load_parameters()
        self._update_impact()
        self._schedule_preview()
        self._notify_draft_changed()

    def _net_mode_changed(self, checked):
        if self._building:
            return
        for path, edit in self._parameter_edits.items():
            if _net_field(path):
                edit.setEnabled(checked)
                if getattr(self, "_workbench_navigation", False):
                    self.parameter_scroll.widget().layout().setRowVisible(edit, checked or not edit.text())
        if getattr(self, "_workbench_navigation", False):
            self.net_restore.setVisible(checked)
            self.net_restore.setEnabled(checked)
        self._notify_draft_changed()

    def _parameter_changed(self, path):
        if self._building:
            return
        self._preview_candidate = True
        try:
            value = float(self._parameter_edits[path].text()) / self._parameter_scale(path)
            if math.isfinite(value) and value >= 0:
                if self._editing_current_structure() and value == self._parameter_baseline.get(path):
                    self._overrides.pop(path, None)
                else:
                    self._overrides[path] = value
        except ValueError:
            pass
        if self._editing_current_structure():
            self._preview_candidate = self._has_parameter_draft()
        if self._replacement_rows:
            from 土石方计算.services.section_scheme_bindings import draft_section_scheme_fields
            scheme = self._parameter_scheme()
            source, _ = draft_section_scheme_fields(self._current_part(), scheme, self._overrides)
            self._refresh_replacement_rows(source, scheme)
        self._update_impact()
        self._schedule_preview()
        self._notify_draft_changed()
