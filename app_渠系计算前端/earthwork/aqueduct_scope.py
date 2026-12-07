"""Construction scope shown in the aqueduct workspace before and after calculation."""
from collections import defaultdict
from copy import deepcopy
import math

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from 土石方计算.services.aqueduct_body import BODY_TYPES as AQUEDUCT_TYPES
from 土石方计算.services.aqueduct_components import quantity_rule_items
from .theme import set_role


_CATEGORIES = {"tie_rod": "拉杆", "support": "支座与垫石", "pier": "墩台排架",
               "foundation": "基础与桩基", "joint_waterstop": "接缝止水"}
_UNITS = {"m3": "m³", "m2": "m²", "count": "件"}


def aqueduct_overview(asset, *, issues=(), alignment=None, terrain_basis=None):
    section = asset.get("section") or {}
    cfg = section.get("aqueduct_body")
    spans = cfg.get("spans") if isinstance(cfg, dict) else None
    shape = "矩形" if asset.get("section_type") == "aqueduct_rectangular" else "U 形"
    body = (f"{shape} · {len(spans)} 跨" if isinstance(spans, (list, tuple)) and spans else
            "简化断面" if cfg is None else "布跨待核")
    snapshot = (section.get("aqueduct_frame_layout") or {}).get("generated_snapshot") or {}
    piers = snapshot.get("piers") or []
    excluded = set(section.get("quantity_scope_not_applicable") or [])
    lower = "未配排架基础"
    if piers:
        piles = sum(len(p.get("piles", ())) for p in piers)
        lower = f"{len(piers)} 墩" + (f" · {piles} 桩" if piles else "")
    elif snapshot.get("columns"):
        lower = f"{len({row['station'] for row in snapshot['columns']})} 排架"
        if snapshot.get("foundations"):
            lower += f" · {len(snapshot['foundations'])} 基础"
    elif {"pier", "foundation"} <= excluded:
        lower = "下部不适用"
    declared = {item.get("scope_category") for item in section.get("discrete_components", ())
                if item.get("enabled", True)}
    if section.get("quantity_rules"):
        try:
            declared.update(item.get("scope_category") for item in quantity_rule_items(asset) if item["quantity"] > 0)
        except (KeyError, TypeError, ValueError):
            return body, "分项待核", "待补参数"
    if not piers and not snapshot.get("columns") and declared & {"pier", "foundation"}:
        lower = "已配置手工构件"
    if snapshot.get("columns"):
        declared.add("pier")
    if snapshot.get("foundations"):
        declared.add("foundation")
    ready = bool(piers) or {"pier", "foundation"} <= declared | excluded
    status = "可算" if ready else "仅槽身·待配下部" if lower == "未配排架基础" else "下部范围待核"
    stale = any(task.action == "aqueduct_frames" and task.asset_id == asset.get("asset_id") for task in issues)
    if not stale and snapshot and (alignment is not None or terrain_basis is not None):
        from 土石方计算.services.aqueduct_frames import frame_sources_changed
        stale = frame_sources_changed(asset, alignment=alignment, terrain_basis=terrain_basis)
    if stale:
        lower += " · 待刷新"
        status = "排架待刷新"
    return body, lower, status


def waterstop_status(asset):
    section = asset.get("section") or {}
    body = section.get("aqueduct_body")
    if isinstance(body, dict) and (body.get("waterstop") or {}).get("enabled"):
        return "止水按跨缝计量"
    if any(rule.get("scope_category") == "joint_waterstop" and rule.get("enabled", True)
           for rule in section.get("quantity_rules", ())):
        return "止水已配置"
    if "joint_waterstop" in (section.get("quantity_scope_not_applicable") or []):
        return "止水不适用"
    return "止水待核"


def _scope_quantities(asset, route_id, result):
    section = asset.get("section") or {}
    totals = defaultdict(lambda: defaultdict(float))
    declarations = {item.get("component_id", item.get("id")): item.get("scope_category")
                    for field in ("quantity_rules", "discrete_components", "component_specs")
                    for item in section.get(field, ())}
    def add(item):
        category = item.get("scope_category") or declarations.get(item.get("parent_component_id", item.get("component_id")))
        value = item.get("quantity", 0.)
        if category in _CATEGORIES and value > 0:
            totals[category][item["unit"]] += value

    aid = asset["asset_id"]
    owners = {row["asset_id"] for row in (result or {}).get("rows", ()) if row.get("route_id") == route_id
              and row.get("original_asset_id", row["asset_id"]) == aid}
    if owners:
        for item in result.get("quantity_items", ()):
            if ((item.get("route_id") == route_id and item.get("asset_id") in owners)
                    or (item.get("parent_route_id") == route_id and item.get("parent_asset_id") in owners)):
                add(item)
        return totals, True

    from 土石方计算.services.aqueduct_substructure_takeoff import pier_quantity_items
    from 土石方计算.services.aqueduct_body_takeoff import preview_body_range
    for pier in ((section.get("aqueduct_frame_layout") or {}).get("generated_snapshot") or {}).get("piers", ()):
        for item in pier_quantity_items(asset, pier, pit_measured=False):
            add(item)
    if section.get("aqueduct_body"):
        volume = preview_body_range(asset)["ties_m3"]
        add({"scope_category": "tie_rod", "quantity": volume, "unit": "m3"})
    for item in section.get("discrete_components", ()):
        if not item.get("enabled", True) or item.get("scope_category") not in _CATEGORIES:
            continue
        if any(item.get(key) is None for key in ("station_start","station_end","width","top_elevation","bottom_elevation")):
            continue
        start = max(asset["station_start"],item["station_start"])
        end = min(asset["station_end"],item["station_end"])
        height = item["top_elevation"] - item["bottom_elevation"]
        if end > start and height > 0:
            add({**item,"unit":"m3","quantity":(end-start)*item["width"]*height})
    for item in quantity_rule_items(asset):
        add(item)
    return totals, False


class AqueductScopePanel(QScrollArea):
    changed = Signal(dict, str)
    manual_requested = Signal()
    body_requested = Signal()
    frames_requested = Signal(str)
    draft_changed = Signal()

    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        panel = QWidget()
        self.setWidget(panel)
        layout = QVBoxLayout(panel)
        layout.setAlignment(Qt.AlignTop)
        matrix = QGroupBox("本段工程量范围")
        grid = QGridLayout(matrix)
        self.rows = {}
        self.configure_links = {}
        self._drafts = {}
        self._loading = False
        for i, (key, name) in enumerate(_CATEGORIES.items()):
            grid.addWidget(QLabel(name), i, 0)
            state = QLabel()
            state.setWordWrap(True)
            grid.addWidget(state, i, 1)
            check = QCheckBox("本工程不适用")
            check.setAccessibleName(name + "本工程不适用")
            check.clicked.connect(lambda checked, category=key: self._exclude(category, checked))
            grid.addWidget(check, i, 2)
            action = QPushButton("去配置 →")
            action.clicked.connect(lambda _, category=key: self._configure(category))
            grid.addWidget(action, i, 3)
            self.configure_links[key] = action
            self.rows[key] = state, check
        grid.setColumnStretch(1, 1)
        layout.addWidget(matrix)
        card = QGroupBox("跨缝止水带")
        form = self.stop_form = QFormLayout(card)
        self.joints = QLabel()
        self.configure_body = QPushButton("配置槽身与布跨…")
        self.configure_body.clicked.connect(self.body_requested)
        self.material = QLineEdit()
        self.single = QLineEdit()
        self.single.setPlaceholderText("按槽身外周长")
        form.addRow(self.joints)
        form.addRow(self.configure_body)
        form.addRow("止水材质", self.material)
        form.addRow("单缝长度（m）", self.single)
        actions = QHBoxLayout()
        self.generate = set_role(QPushButton("按跨缝计入止水带"), "primary")
        self.generate.clicked.connect(lambda: self._save_waterstop(True))
        self.remove = QPushButton("取消计入")
        self.remove.clicked.connect(lambda: self._save_waterstop(False))
        actions.addStretch()
        actions.addWidget(self.remove)
        actions.addWidget(self.generate)
        form.addRow(actions)
        self.message = set_role(QLabel(), "warning")
        self.message.setWordWrap(True)
        form.addRow(self.message)
        layout.addWidget(card)
        manual = QPushButton("高级手工构件补充…")
        manual.clicked.connect(self.manual_requested)
        layout.addWidget(manual, 0, Qt.AlignLeft)
        self.asset = {}
        self._result = None
        self._route_id = None
        self.material.textChanged.connect(self._remember)
        self.single.textChanged.connect(self._remember)

    def _configure(self, category):
        if category == "joint_waterstop" and self.generate.isEnabled():
            self.ensureWidgetVisible(self.material)
            self.material.setFocus(Qt.OtherFocusReason)
            self.material.selectAll()
        elif category in ("joint_waterstop", "tie_rod"):
            self.body_requested.emit()
        else:
            self.frames_requested.emit(category)

    def set_asset(self, asset, route_id, result, *, stale=False):
        if self.asset is asset and self._result is result and self._route_id == route_id and getattr(self, "_stale", False) == stale:
            return
        self._loading = True
        self._stale = stale
        self.asset, self._result, self._route_id = asset, result, route_id
        section = asset.get("section") or {}
        cfg = section.get("aqueduct_body")
        cfg = cfg if isinstance(cfg, dict) else {}
        excluded = section.get("quantity_scope_not_applicable") or []
        self.message.clear()
        self.single.setStyleSheet("")
        self.material.setStyleSheet("")
        try:
            totals, measured = _scope_quantities(asset, route_id, result)
        except (KeyError, TypeError, ValueError) as error:
            totals, measured = {}, False
            self.message.setText(str(error))
        declared = {item.get("scope_category") for field in ("discrete_components", "component_specs", "quantity_rules")
                    for item in section.get(field, ()) if item.get("enabled", True)}
        for key, (label, check) in self.rows.items():
            values = totals.get(key) or {}
            text = " · ".join(f"{value:.0f} 件" if unit == "count" and value.is_integer()
                              else f"{value:.3f} {_UNITS.get(unit, unit)}" for unit, value in values.items())
            configured = key in declared
            if key in excluded:
                status, role = ("已有计量 · 请核对不适用标记", "warning") if values else ("本工程不适用", "muted")
            elif stale and key in {"pier", "foundation", "support"}:
                status, role = "排架待刷新 · 旧快照", "warning"
            elif values:
                status, role = ("已计入" if measured else "预计计入") + " · " + text, "success"
            elif configured:
                status, role = "已配置 · 待核量", "chip"
            else:
                status, role = "待核对", "warning"
            self.configure_links[key].setVisible(status == "待核对")
            label.setText(status)
            set_role(label, role)
            check.setChecked(key in excluded)
            check.setEnabled(key in excluded or not (values or configured))
        from 土石方计算.services.aqueduct_body_takeoff import body_waterstop_stations
        try:
            count = len(body_waterstop_stations(asset))
        except (KeyError, TypeError, ValueError) as error:
            count = 0
            self.message.setText(str(error))
        spec = cfg.get("waterstop") or {}
        self.joints.setText(f"本段 {count} 道伸缩缝" if cfg else "配置施工图槽身后可按跨缝计量")
        self.configure_body.setVisible(not cfg)
        applicable = bool(count and "joint_waterstop" not in excluded)
        for widget in (self.material, self.single):
            self.stop_form.setRowVisible(widget, applicable)
        self.material.setText(spec.get("material") or "橡胶止水带 651 型")
        value = spec.get("length_per_joint_m")
        self.single.setText("" if value is None else f"{value:.3f}".rstrip("0").rstrip("."))
        self._baseline = [self.material.text(), self.single.text()]
        key = (route_id, asset.get("asset_id"))
        if applicable and key in self._drafts:
            self.material.setText(self._drafts[key][0])
            self.single.setText(self._drafts[key][1])
        self._loading = False
        if cfg:
            from 土石方计算.services.aqueduct_body import body_outer_length
            try:
                self.single.setPlaceholderText(f"外周长 {body_outer_length(cfg['template_id'], cfg.get('overrides')):.3f} m")
            except (ValueError, KeyError, TypeError):
                self.single.setPlaceholderText("按槽身外周长")
        self.generate.setEnabled(bool(count and "joint_waterstop" not in excluded))
        self.remove.setVisible(bool(spec.get("enabled")))
        self.generate.setText("更新止水设置" if spec.get("enabled") else "按跨缝计入止水带")
        self.message.setVisible(bool(self.message.text()))

    def _remember(self, *_):
        if self._loading or not self.asset:
            return
        key = self._route_id, self.asset.get("asset_id")
        values = [self.material.text(), self.single.text()]
        if values == self._baseline:
            self._drafts.pop(key, None)
        else:
            self._drafts[key] = values
        self.draft_changed.emit()

    def export_draft(self, group):
        route = group.get("route_id")
        return {p["asset_id"]: self._drafts[route, p["asset_id"]][:]
                for p in group.get("parts", ()) if (route, p["asset_id"]) in self._drafts}

    def restore_draft(self, group, drafts):
        route = group.get("route_id")
        for part in group.get("parts", ()):
            key = route, part["asset_id"]
            values = drafts.get(part["asset_id"])
            if isinstance(values, list) and len(values) == 2 and all(isinstance(v, str) for v in values):
                self._drafts[key] = values[:]
            else:
                self._drafts.pop(key, None)
        if self.asset and self._route_id == route:
            asset = self.asset
            self.asset = {}
            self.set_asset(asset, route, self._result, stale=self._stale)

    def _exclude(self, category, checked):
        updated = deepcopy(self.asset)
        section = updated.setdefault("section", {})
        values = list(section.get("quantity_scope_not_applicable", ()))
        if checked and category not in values:
            values.append(category)
        elif not checked and category in values:
            values.remove(category)
        section["quantity_scope_not_applicable"] = values
        self.changed.emit(updated, _CATEGORIES[category] + ("已标为不适用。" if checked else "已恢复范围核对。"))

    def _save_waterstop(self, enabled):
        updated = deepcopy(self.asset)
        cfg = updated["section"]["aqueduct_body"]
        try:
            if enabled:
                material = self.material.text().strip()
                length = float(self.single.text()) if self.single.text().strip() else None
                if not material or length is not None and (not math.isfinite(length) or length <= 0):
                    raise ValueError("请填写止水材质及正数单缝长度，留空时采用槽身外周长。")
                cfg["waterstop"] = dict(enabled=True, material=material, length_per_joint_m=length)
                from 土石方计算.services.aqueduct_body_takeoff import validate_body_components
                validate_body_components(updated)
                quantity_rule_items(updated)
            else:
                cfg["waterstop"] = dict(cfg.get("waterstop") or {}, enabled=False)
        except (TypeError, ValueError) as error:
            field = self.single if self.material.text().strip() else self.material
            field.setFocus()
            field.selectAll()
            field.setStyleSheet("border:1px solid #bb3838")
            self.ensureWidgetVisible(field)
            self.message.setText("请填写止水材质及正数单缝长度，留空时采用槽身外周长。" if "could not convert" in str(error) else str(error))
            self.message.show()
            return
        self.single.setStyleSheet("")
        self.material.setStyleSheet("")
        self._drafts.pop((self._route_id,self.asset.get("asset_id")), None)
        self.changed.emit(updated, "跨缝止水带计量已更新。")
        self.draft_changed.emit()
        return True
