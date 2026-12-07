"""Whole-line construction preparation and scope editing for the workbench."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace

from PySide6.QtCore import QRect, QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics
from PySide6.QtWidgets import (
    QCheckBox, QLineEdit, QComboBox, QHeaderView, QHBoxLayout, QLabel, QPushButton, QStackedWidget, QTabWidget,
    QButtonGroup, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from 土石方计算.io.network_exporter import SECTION_NAMES
from 土石方计算.services.batch_cover_profiles import (
    ENGINEERING_COVER_CONTROL_STEP_M, cover_parameters, has_supplied_design_profile, is_pressure_cover_asset,
)
from 土石方计算.services.earthwork_scope import (
    is_trenchless_exclusion, trenchless_edit_key, trenchless_excavation_quantities, trenchless_exclusion, trenchless_exclusions,
    trenchless_live_route_id, trenchless_method, trenchless_source_nominal_diameter, update_trenchless_section,
    TRENCHLESS_SECTION_OVERRIDE,
)
from 土石方计算.services.imported_design_profiles import _route_fingerprint, _route_namespace
from 土石方计算.services.section_scheme_bindings import format_station
from 土石方计算.services.sluice_gate import gate_missing_fields, gate_reference_asset, gate_station_range, is_sluice_gate
from 土石方计算.services.transition_connections import connection_needs_settings, connection_state_label
from 土石方计算.services.workbench_automatic_ranges import restore_workbench_automatic_ranges
from 土石方计算.services.workbench_calculator import asset_requires_section_terrain
from 土石方计算.services.workbench_scope import (
    calculation_asset_data_issue, missing_construction_fields, supports_partial_calculation, schedule_scopes,
)

from 土石方计算.services.sluice_gate import is_sluice_gate
from .workbench_history import records_edit
from .choice_display import ChoiceDisplay
from .aqueduct_scope import AQUEDUCT_TYPES, aqueduct_overview
from .pipe_profile_mapping import profile_key
from .pipe_section_form import excavation_slope_text, paired_values
from .readiness_widgets import PreparationActions, ScopeSummary, SCOPE_REMINDER_ROLE, STATUS_COLORS, STATUS_ROLE, StatusPillDelegate
from .trenchless_section import TrenchlessSectionCard
from .theme import set_role


_PIPE_OBJECT_ROLE = Qt.UserRole + 3
_CHANNEL_PROFILE_SCOPE_ROLE = Qt.UserRole + 5
_BADGE_ROLE = Qt.UserRole + 9
_PROFILE_SOURCE_ROLE = Qt.UserRole + 11
_PROFILE_DETAILS_ROLE = Qt.UserRole + 13


from 土石方计算.services.quantity_terms import construction_field_label


@dataclass(frozen=True)
class PreparationTask:
    route_id: str
    asset_id: str
    name: str
    route_name: str
    span: str
    message: str
    action: str
    action_label: str
    field: str | None = None


@dataclass(frozen=True)
class PreparationPart:
    asset_id: str
    span: str
    enabled: bool
    editable: bool
    status: str
    is_bore: bool = False
    requires_terrain: bool = True


@dataclass(frozen=True)
class PreparationRow:
    route_id: str
    asset_id: str
    route_name: str
    name: str
    structure: str
    span: str
    status: str
    parts: tuple[PreparationPart, ...]
    issues: tuple[PreparationTask, ...] = ()
    detail: str = ""
    route_group: str = ""
    start: float | None = None
    is_bore: bool = False
    bore_sections: tuple[tuple[str, dict], ...] = ()
    flow_section: str = ""
    transition_id: str = ""
    transition_state: str = ""


@dataclass(frozen=True)
class PreparationSnapshot:
    rows: tuple[PreparationRow, ...]
    allow_partial: bool
    schedules: tuple = ()

    @property
    def ready(self):
        return tuple(row for row in self.rows if row.status == "ready")

    @property
    def pending(self):
        return tuple(row for row in self.rows if row.status == "pending")

    @property
    def excluded(self):
        return tuple(row for row in self.rows if row.status == "excluded")

    @property
    def tasks(self):
        return tuple(task for row in self.rows for task in row.issues)

    @property
    def has_ready_work(self):
        return any(row.status == "ready" or any(part.status == "ready" for part in row.parts)
                   for row in self.rows)

    @property
    def priority_task(self):
        if not self.has_ready_work:
            return next(iter(self.tasks), None)
        if not self.allow_partial:
            return next((task for task in self.tasks if task.action not in {"bore_source", "transition"}), None)
        return None

def route_identity(network):
    if network is None:
        return ""
    return str(network.get("route_id") or network.get("network_id") or network.get("source_identity") or "")


def asset_root(asset):
    return str(asset.get("section_scheme_root_asset_id") or asset.get("drawing_root_asset_id")
               or asset.get("parent_asset_id") or asset.get("asset_id") or "")


def _span(asset, prefix):
    start, end = asset.get("station_start"), asset.get("station_end")
    try:
        if start is not None and end is not None:
            return f"{format_station(start, prefix, fixed_precision=True)} ～ {format_station(end, prefix, fixed_precision=True)}"
    except ValueError:
        pass
    return "桩号待补"


def building_structure(asset):
    if is_sluice_gate(asset):
        return "闸"
    method = trenchless_method(asset)
    if method:
        return method["method"]
    kind = asset.get("kind")
    if kind in {"pipe", "pressure_pipe"}:
        return "有压管道"
    if kind == "siphon":
        return "倒虹吸"
    return SECTION_NAMES.get(asset.get("section_type"), asset.get("section_type") or "基坑")


def building_display_name(asset, structure=None):
    for field in ("base_name", "name"):
        name = str(asset.get(field) or "").strip()
        if name not in {"", "-", "—", "/", "未命名"}:
            return name
    return structure or building_structure(asset)


def flow_section_label(value):
    label = str(value or "").strip()
    if not label or "流量段" in label:
        return label
    return f"第{label}流量段" if label.isdecimal() else f"流量段 {label}"


def _missing_value(asset, field):
    value = asset
    for key in field.split("."):
        value = value.get(key) if isinstance(value, dict) else None
    return value is None or isinstance(value, (list, dict)) and not value


def _preparation_part(network, asset):
    if network is None:
        return (), ""
    cover = is_pressure_cover_asset(asset) and not has_supplied_design_profile(asset)
    issue = calculation_asset_data_issue(network, asset, require_profile=not cover)
    if issue:
        code, message = issue
        directions = {"missing_alignment": ("source", "核对线路资料"),
                      "missing_station_range": ("source", "核对设计桩号"),
                      "missing_profile": ("profile", "设置设计纵断面"
                                          if is_pressure_cover_asset(asset) else "补充设计纵断面")}
        return ((message, *directions[code]),), ""
    detail = ""
    if cover:
        try:
            owner = network
            if isinstance(network["alignment"], dict):
                from 土石方计算.services.network_alignment import NetworkAlignment
                owner = {**network, "alignment": NetworkAlignment.from_dict(network["alignment"])}
            cover_parameters(owner, asset, ENGINEERING_COVER_CONTROL_STEP_M)
        except (ValueError, TypeError, KeyError) as error:
            return ((f"覆土纵断面待核：{error}", "parameters", "核对管道与覆土参数"),), ""
        detail = "算量时按当前地形复核覆土纵断面" if asset.get("cover_preview_confirmed") else "算量时按覆土生成纵断面"
    fields = set(asset.get("missing_fields", ())) | set(asset.get("source_missing_fields", ()))
    try:
        fields.update(missing_construction_fields(asset, check_tunnel_section=True))
    except ValueError as error:
        return ((str(error), "parameters", "核对分层开挖参数"),), ""
    fields.difference_update({"alignment", "station_range", "design_profile"})
    section = asset.get("section") or {}
    if asset.get("section_type") in AQUEDUCT_TYPES and section.get("aqueduct_body") is not None:
        from 土石方计算.services.aqueduct_body_takeoff import adopted_layout, validate_body_components
        try:
            adopted_layout(asset)
            validate_body_components(asset)
        except (TypeError, KeyError, ValueError) as error:
            return ((str(error), "parameters", "核对槽身尺寸与布跨"),), ""
    if asset.get("section_type") in AQUEDUCT_TYPES and section.get("quantity_rules"):
        from 土石方计算.services.aqueduct_components import quantity_rule_items
        try:
            quantity_rule_items(asset)
        except (TypeError, KeyError, ValueError) as error:
            return ((str(error), "parameters", "核对附属分项"),), ""
    if section.get("wall_thickness") is not None:
        fields.difference_update({"section.wall_thickness_left", "section.wall_thickness_right"})
    missing = [field for field in sorted(fields) if _missing_value(asset, field)]
    if missing:
        names = [construction_field_label(field) for field in missing]
        return ((f"待补 {'、'.join(names)}", "parameters", "核对施工参数", missing[0]),), ""
    scheme = (asset.get("section_scheme_binding") or {}).get("scheme_snapshot")
    if scheme:
        from 土石方计算.services.section_scheme_bindings import missing_scheme_parameters
        missing = missing_scheme_parameters(asset, scheme)
        if missing:
            field = missing[0]
            return ((f"采用方案待补 {construction_field_label(field)}", "parameters", "核对施工参数", field),), ""
    return (), detail


def _bore_identity_and_issues(record):
    rows = trenchless_excavation_quantities([record]).get("trenchless_excavation_rows", ())
    if not rows:
        return None, (("非开挖洞挖量待补：缺少有效施工资料", "bore_source", "核对非开挖设计资料"),), None
    row = rows[0]
    source = record.get("original_asset_snapshot") or record
    row["source_nominal_diameter_m"] = trenchless_source_nominal_diameter(source)
    if "source_nominal_diameter_m" in source:
        row["nominal_source_label"] = "批量计算表"
    elif str(record.get("source_identity") or "").startswith("water_profile:"):
        row["nominal_source_label"] = "水面线"
    else:
        row["nominal_source_label"] = "工程设计资料"
    config = record.get(TRENCHLESS_SECTION_OVERRIDE)
    if isinstance(config, dict):
        if "nominal_diameter_m" in config:
            row["nominal_override_m"] = row["pipe_diameter_m"]
        if "source_station_range" in config:
            row["source_station_range"] = config["source_station_range"]
    source_id = row["source_identity"] or row["asset_id"]
    identity = (row["route_id"], source_id, row["construction_method"],
                row["station_start"], row["station_end"]) if source_id else None
    issues = ((f"{row['construction_method']}洞挖量待补：{row['issue']}",
               "bore_source", "核对非开挖设计资料"),) if row["status"] == "pending" else ()
    return identity, issues, row


def _display_routes(source, channel_name):
    """Use shared source geometry for display groups, retaining precise edit keys."""
    networks = source.get("networks", ())
    groups = {}
    names = {}
    hydraulic_groups = set()
    references = {}
    for network in networks:
        route = route_identity(network)
        kind = (network.get("source") or {}).get("kind")
        if kind in {"estimated_water_profile_connection", "missing_ip_connection", "native_transition_connection"}:
            continue
        fingerprint = _route_fingerprint(network) if network.get("source_route_extent") else None
        namespace = _route_namespace(network)
        key = (namespace, fingerprint, network.get("station_prefix")) if fingerprint and namespace[0] else route
        group = groups.setdefault(key, route)
        name = str(network.get("name") or route)
        if kind == "water_profile_panel":
            hydraulic_groups.add(group)
            name = channel_name or name
        names[route] = group, name
        for asset in network.get("assets", ()):
            for identifier in (asset_root(asset), asset.get("asset_id")):
                if identifier:
                    references.setdefault(str(identifier), set()).add((group, name))

    estimates = {str(item.get("asset_id")): str(item.get("reference_asset_id"))
                 for item in source.get("connector_estimates", ()) if item.get("reference_asset_id")}
    main = names[next(iter(hydraulic_groups))] if len(hydraulic_groups) == 1 else None
    for network in networks:
        route = route_identity(network)
        if route in names:
            continue
        kind = (network.get("source") or {}).get("kind")
        if kind == "estimated_water_profile_connection":
            owners = references.get(estimates.get(route, ""), set())
            if len(owners) == 1:
                names[route] = next(iter(owners))
            elif not owners and route in estimates and main:
                # Some estimated connectors reference a water-profile row which
                # has no live earthwork asset. The owning water-profile source
                # is still explicit when the project has one hydraulic group.
                names[route] = main
        elif kind in {"missing_ip_connection", "native_transition_connection"} and main:
            names[route] = main
        names.setdefault(route, (route, str(network.get("name") or route)))
    if main:
        names.setdefault("water_profile", main)
    return names


def pending_connection_entries(source, displayed_routes, channel_name):
    for candidate in source.get("transition_candidates") or ():
        identifier = candidate.get("candidate_id")
        if not identifier:
            continue
        route_id = str(candidate.get("route_id") or "water_profile")
        route_group, route_name = displayed_routes.get(
            route_id, ("", candidate.get("route_name") or channel_name or "连接段"))
        name = candidate.get("name") or "连接段"
        span = _span(candidate, "K")
        detail = "；".join(candidate.get("reasons") or ["核对连接断面、尺寸与高程"])
        task = PreparationTask(route_id, identifier, name, route_name, span,
                               detail, "transition", "渐变与衔接缺口")
        pending = connection_needs_settings(candidate) and candidate.get("status") not in {"excluded", "disabled"}
        state = connection_state_label(candidate)
        row = PreparationRow(route_id, identifier, route_name, name, "连接段", span, "pending" if pending else "excluded", (),
                             issues=(task,) if pending else (), detail=detail if pending else state, route_group=route_group,
                             start=candidate.get("station_start"), transition_id=identifier, transition_state=state)
        yield candidate, row


def preparation_snapshot(inputs, *, channel_name="", terrain=None):
    """Summarize the ranges selected for a fresh run without modifying the project."""
    from 土石方计算.services.default_section_schemes import ensure_default_section_schemes, pending_default_section_assets

    terrain_basis = None
    source = restore_workbench_automatic_ranges(inputs)
    default_pending = {id(asset) for _, asset in pending_default_section_assets(source)}
    default_catalog = None
    displayed_routes = _display_routes(source, channel_name)
    groups = {}
    for network in source.get("networks", ()):
        for asset in network.get("assets", ()):
            groups.setdefault((route_identity(network), asset_root(asset)), []).append((network, asset))
    for asset in source.get("pits", ()):
        if not asset.get("generated_aqueduct_foundation"):
            groups.setdefault(("", asset_root(asset)), []).append((None, asset))

    from 土石方计算.services.workbench_scope import stale_material_owners
    scopes = schedule_scopes(source)
    stale_materials = stale_material_owners(source, scopes)
    pipe_connections = {}
    if any(connection_needs_settings(c) for c in source.get("transition_candidates", ())):
        from 土石方计算.services.pipe_axis_continuity import inspect_pipe_axis_continuity
        for owner in source.get("networks", ()):
            if any(is_pressure_cover_asset(a) for a in owner.get("assets", ())):
                for issue in inspect_pipe_axis_continuity(owner)["diagnostics"]:
                    if issue["code"] in {"pipe_axis_transition_undefined", "profile_jump"}:
                        pipe_connections.setdefault((route_identity(owner), issue["asset_id"]), issue["message"])
    rows = []
    live_ids = set()
    effective_bores = set()
    for (route_id, asset_id), members in groups.items():
        network, first = members[0]
        route_group, route_name = displayed_routes.get(route_id, ("", "独立建筑物"))
        prefix = (network or {}).get("station_prefix") or "K"
        method = trenchless_method(first)
        structure = method["method"] if method else building_structure(first)
        name = building_display_name(first, structure)
        parts, issues, annotations = [], [], []
        bounds = []
        bore_sections = []
        for owner, asset in members:
            identifier = str(asset.get("asset_id") or asset_id)
            live_ids.add((route_id, identifier))
            span = _span(asset, prefix) if owner is not None else "局部建筑物"
            gate = is_sluice_gate(asset)
            if gate:
                start, end = gate_station_range(asset)
                if start is not None and end is not None:
                    span = _span({"station_start": start, "station_end": end}, prefix)
                    bounds.append((start, end))
                elif asset.get("gate_station") is not None:
                    station = float(asset["gate_station"])
                    span = f"中心 {format_station(station, prefix, fixed_precision=True)}"
                    bounds.append((station, station))
            if asset.get("station_start") is not None and asset.get("station_end") is not None:
                bounds.append((float(asset["station_start"]), float(asset["station_end"])))
            enabled = asset.get("enabled", True)
            # A previous run's object deferral is reevaluated with current inputs.
            # Preserve the calculator's route identity order for bore records.
            bore_route = trenchless_live_route_id(owner) if owner else None
            bore = trenchless_exclusion(asset, route_id=bore_route) if enabled else None
            scoped = gate or bore is not None or asset_requires_section_terrain({**asset, "calculation_deferred": None})
            profile_gap = (asset.get("pipe_profile_choice") == "pending_gap"
                           and (asset.get("pipe_profile_partition") or {}).get("enabled_before_gap", True))
            if profile_gap:
                part_issues = (("设计纵断面缺口待补", "profile", "补充纵断面来源"),)
            elif enabled and gate:
                missing = gate_missing_fields(asset, gate_reference_asset(source, owner, asset))
                names = "、".join(construction_field_label(field) for field in missing)
                part_issues = ((f"待补 {names}", "gate", "设置闸室结构", missing[0]),) if missing else ()
            elif bore:
                identity, part_issues, measured = _bore_identity_and_issues(bore)
                if identity is not None and owner is not None:
                    effective_bores.add(identity)
                if measured is not None:
                    if asset.get("calculation_deferred") or asset.get("pipe_profile_choice") == "pending_gap":
                        measured["editable"] = False
                    bore_sections.append((span, measured))
            elif enabled and scoped:
                part_issues, annotation = _preparation_part(owner, asset)
                if id(asset) in default_pending and any(issue[1] == "parameters" for issue in part_issues):
                    if default_catalog is None:
                        from 土石方计算.services.section_scheme_catalog import load_section_schemes
                        from 土石方计算.services.section_scheme_bindings import validate_section_scheme_bindings
                        default_catalog = load_section_schemes() if validate_section_scheme_bindings(source)["valid"] else []
                    if default_catalog:
                        # Only this unbound range needs a preview. Preparing the entire project
                        # for every row would repeatedly copy unrelated routes into the UI.
                        one_route = {"route_id": route_id, "assets": [asset]}
                        prepared, report = ensure_default_section_schemes({"networks": [one_route]}, default_catalog)
                        if report["applied_count"]:
                            adopted = prepared["networks"][0]["assets"][0]
                            part_issues, annotation = _preparation_part(owner, adopted)
                if annotation:
                    annotations.append(annotation)
            else:
                part_issues = ()
            if enabled and (route_id, identifier) in pipe_connections:
                part_issues = ((pipe_connections[route_id, identifier], "profile", "管线纵断面衔接"), *part_issues)
            elif profile_gap and source.get("transition_candidates"):
                part_issues = (("设计纵断面缺口待补", "profile", "管线纵断面衔接"),)
            if enabled and owner and (asset.get("section") or {}).get("aqueduct_frame_layout"):
                from 土石方计算.services.aqueduct_frames import frame_source_changes, _height_terrain_basis
                if terrain is not None and terrain_basis is None:
                    terrain_basis = _height_terrain_basis(terrain)
                changes = frame_source_changes(asset, alignment=owner.get("alignment"), terrain_basis=terrain_basis)
                if changes:
                    part_issues = (*part_issues, ("、".join(changes) + "已变化，排架待刷新", "aqueduct_frames", "刷新排架与基础"))
            if enabled and (route_id, identifier) in stale_materials:
                part_issues = (*part_issues, (stale_materials[route_id, identifier],
                                              "special_materials", "核对特殊施工段"))
            status = ("pending" if part_issues else "ready") if profile_gap or enabled and scoped else "excluded"
            parts.append(PreparationPart(identifier, span, enabled, not asset.get("generated_aqueduct_foundation"),
                                         status, is_bore=bool(bore), requires_terrain=not gate))
            issues.extend(PreparationTask(route_id, identifier, name, route_name, span, *issue)
                          for issue in part_issues)

        flags = {part.status for part in parts}
        status = "pending" if "pending" in flags else "ready" if "ready" in flags else "excluded"
        span = parts[0].span
        if bounds and len(parts) > 1:
            span = _span({"station_start": min(start for start, _ in bounds),
                          "station_end": max(end for _, end in bounds)}, prefix)
        if method and status == "ready":
            detail = "非开挖圆孔单列"
        elif "excluded" in flags and len(flags) > 1:
            detail = "部分区段不计"
        elif status == "excluded":
            detail = "手动排除" if not any(part.enabled for part in parts) else "按现有计量范围排除"
        else:
            detail = "；".join(dict.fromkeys(annotations))
        rows.append(PreparationRow(route_id, asset_id, route_name, name, structure, span,
                                   status, tuple(parts), tuple(issues), detail, route_group,
                                   min((start for start, _ in bounds), default=None),
                                   is_bore=bool(method), bore_sections=tuple(bore_sections),
                                   flow_section=flow_section_label(first.get("flow_section"))))

    archived_rows = []
    # The calculator reads archived bores first, then replaces their matching
    # identities with live objects. Among archived copies the last one wins.
    for record in reversed(source.get("excluded", ())):
        route_id = str(record.get("route_id") or record.get("network_id") or "")
        identifier = str(record.get("asset_id") or record.get("source_identity") or "")
        if (route_id, identifier) in live_ids or not route_id and any(key[1] == identifier for key in live_ids):
            continue
        trenchless = is_trenchless_exclusion(record)
        measured = None
        part_issues = ()
        if trenchless:
            identity, part_issues, measured = _bore_identity_and_issues(record)
            if identity is not None:
                if identity in effective_bores:
                    continue
                effective_bores.add(identity)
        route_group, route_name = displayed_routes.get(route_id,
            (route_id, record.get("route_name") or route_id or "其他建筑物"))
        name = str(record.get("name") or record.get("construction_method") or "独立对象")
        span = _span(record, "K")
        issues = tuple(PreparationTask(route_id, identifier, name, route_name, span, *issue)
                       for issue in part_issues)
        status = ("pending" if issues else "ready") if trenchless else "excluded"
        detail = "非开挖圆孔单列" if trenchless else str(record.get("reason") or record.get("message") or "现行计量范围外")
        method = trenchless_method(record.get("original_asset_snapshot") or record) or trenchless_method(record)
        structure = method["method"] if method else str(record.get("construction_method") or "—")
        archived_rows.append(PreparationRow(route_id, identifier, route_name, name, structure,
                                            span, status, (), issues=issues, detail=detail,
                                            route_group=route_group, start=record.get("station_start"),
                                            is_bore=trenchless or bool(method),
                                            bore_sections=((span, measured),) if measured else ()))
    rows.extend(reversed(archived_rows))
    candidates = {(route_identity(net), asset.get("asset_id")): asset["transition_candidate_id"]
                  for members in groups.values() for net, asset in members if asset.get("transition_candidate_id")}
    for candidate, entry in pending_connection_entries(source, displayed_routes, channel_name):
        ids = {candidate.get("asset_id"), entry.transition_id, *(candidate.get("asset_ids") or ()),
               *(candidate.get("estimated_asset_ids") or ())}
        matched = False
        for i, row in enumerate(rows):
            if (candidates.get((row.route_id, row.asset_id)) == entry.transition_id or
                    row.asset_id in ids and (not entry.route_group or row.route_group == entry.route_group)):
                rows[i] = replace(row, transition_id=entry.transition_id,
                                  transition_state="不计" if row.status == "excluded" else entry.transition_state)
                matched = True
        if not matched:
            rows.append(entry)
    group_order = {group: order for order, group in enumerate(dict.fromkeys(row.route_group for row in rows))}
    rows.sort(key=lambda row: (group_order[row.route_group], float(row.start) if row.start is not None else float("inf")))
    return PreparationSnapshot(tuple(rows), supports_partial_calculation(source), scopes)


def _label(text, *, heading=False):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    set_role(label, "objectTitle" if heading else "subtitle")
    return label


def _tree(headers, name):
    widget = QTreeWidget()
    widget.setObjectName(name)
    widget.setHeaderLabels(headers)
    widget.setAlternatingRowColors(True)
    widget.setRootIsDecorated(False)
    widget.setUniformRowHeights(True)
    widget.header().setStretchLastSection(False)
    for column in range(len(headers)):
        widget.header().setSectionResizeMode(column, QHeaderView.Stretch if column == 0 else QHeaderView.ResizeToContents)
    return widget


class _WorkbenchObjectDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        station = index.siblingAtColumn(2).data()
        if not station or index.column() != 0:
            return super().paint(painter, option, index)
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        title, opt.text = opt.text, ""
        opt.widget.style().drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)
        bounds = opt.rect.adjusted(3, 3, -3, -2)
        line = QRect(bounds.x(), bounds.y(), bounds.width(), bounds.height() // 2)
        painter.save()
        painter.setRenderHint(painter.RenderHint.Antialiasing)
        state = index.data(STATUS_ROLE)
        if state:
            color = STATUS_COLORS.get("pending" if index.data(SCOPE_REMINDER_ROLE) else state, STATUS_COLORS["pending"])[1]
            painter.setBrush(QColor(color))
            painter.setPen(Qt.NoPen)
            painter.drawEllipse(line.x(), line.center().y() - 3, 6, 6)
            line.adjust(10, 0, 0, 0)
        badge = index.data(_BADGE_ROLE)
        if badge and line.width() >= 65:
            badge_font = QFont(opt.font)
            badge_font.setPixelSize(10)
            painter.setFont(badge_font)
            width = QFontMetrics(badge_font).horizontalAdvance(badge) + 8
            box = QRect(line.right() - width, line.y(), width, line.height())
            background, foreground = STATUS_COLORS.get("pending" if "待" in badge or "部分" in badge or badge == "未应用" else state, STATUS_COLORS["pending"])
            painter.setBrush(QColor(background))
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(box, 4, 4)
            painter.setPen(QColor(foreground))
            painter.drawText(box, Qt.AlignCenter, badge)
            line.adjust(0, 0, -width - 4, 0)
        painter.setFont(opt.font)
        foreground = index.data(Qt.ForegroundRole)
        painter.setPen(foreground.color() if foreground else QColor("#243246"))
        if title.startswith("⇄ "):
            title = title[2:]
            x, y = line.left(), line.center().y()
            painter.drawLine(x, y-2, x+10, y-2)
            painter.drawLine(x+7, y-5, x+10, y-2)
            painter.drawLine(x, y+2, x+10, y+2)
            painter.drawLine(x, y+2, x+3, y+5)
            line.adjust(14, 0, 0, 0)
        painter.drawText(line, Qt.AlignLeft | Qt.AlignVCenter, opt.fontMetrics.elidedText(title, Qt.ElideRight, line.width()))
        station_font = QFont("Consolas")
        station_font.setPixelSize(11)
        station = station.replace(" ～ ", " – ")
        structure = index.siblingAtColumn(1).data() or ""
        structure = {"有压管道": "管道", "定向钻穿越": "定向钻", "矩形暗涵": "暗涵"}.get(structure, structure)
        station = " ".join(filter(None, (structure, station)))
        while QFontMetrics(station_font).horizontalAdvance(station) > bounds.width() and station_font.pixelSize() > 10:
            station_font.setPixelSize(station_font.pixelSize() - 1)
        painter.setFont(station_font)
        painter.setPen(QColor("#596779"))
        painter.drawText(bounds, Qt.AlignLeft | Qt.AlignBottom,
                         QFontMetrics(station_font).elidedText(station, Qt.ElideRight, bounds.width()))
        painter.restore()

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        double_line = index.parent().isValid() and index.siblingAtColumn(2).data()
        size.setHeight(max(size.height() + 6, 43 if double_line else 27))
        return size


class SectionPreparationMixin:
    """Widgets for project preparation, persistent object detail and measurement scope."""

    def _build_section_preparation(self, layout):
        self._section_open_request = None
        self._preparation_snapshot = None
        self._preparation_inputs = None
        self._preparation_channel_name = ""
        self._rendered_preparation = None
        self._rendered_pipe_groups = None
        self._rendered_draft_label = None
        self._rendered_draft_members = frozenset()
        self._scope_snapshot = None
        self._scope_has_draft = None
        self._preparation_items = {}
        self._preparation_pipe_special_items = {}
        self._preparation_pipe_profile_items = {}
        self._preparation_channel_profile_items = {}
        self.section_views = QStackedWidget()
        layout.addWidget(self.section_views, 1)

        separator = QWidget()
        separator.setFixedHeight(1)
        separator.setStyleSheet("background:#DDE3EB;")
        self.workbench_rail_layout.addWidget(separator)
        self.overview_entry_button = QPushButton("全线准备总览")
        self.overview_entry_button.setCheckable(True)
        self.overview_entry_button.clicked.connect(lambda: self._guard(self._show_preparation_overview))
        self.workbench_rail_layout.addWidget(self.overview_entry_button)
        filters = QHBoxLayout()
        self.object_filters = QButtonGroup(self)
        self.object_all = QPushButton("全部")
        self.object_pending = QPushButton("待补")
        for button in (self.object_all, self.object_pending):
            button.setCheckable(True)
            self.object_filters.addButton(button)
            button.clicked.connect(self._filter_preparation_objects)
            filters.addWidget(button)
        self.object_all.setChecked(True)
        self.workbench_rail_layout.addLayout(filters)
        self.object_search = QLineEdit()
        self.object_search.setPlaceholderText("搜索对象名称或桩号")
        self.object_search.setClearButtonEnabled(True)
        self.object_type = QComboBox()
        self.object_type.addItem("全部结构", "")
        self.hide_estimates = QCheckBox("隐藏默认估算连接段")
        for control in (self.object_search, self.object_type, self.hide_estimates):
            self.workbench_rail_layout.addWidget(control)
        self.object_search.textChanged.connect(self._filter_preparation_objects)
        self.object_type.currentIndexChanged.connect(self._filter_preparation_objects)
        self.hide_estimates.toggled.connect(self._filter_preparation_objects)
        self.preparation_tree = _tree(("建筑物", "结构", "桩号范围", "状态"), "sectionPreparationObjects")
        self.preparation_tree.setAccessibleName("工程对象")
        self.preparation_tree.setHeaderHidden(True)
        self.preparation_tree.setRootIsDecorated(True)
        self.preparation_tree.setIndentation(8)
        self.preparation_tree.setUniformRowHeights(False)
        self.preparation_tree.setAlternatingRowColors(False)
        self.preparation_tree.setItemDelegate(_WorkbenchObjectDelegate(self.preparation_tree))
        self.preparation_tree.setStyleSheet("""
            QTreeWidget {background:transparent;border:0;font-size:12px;}
            QTreeWidget::item {padding-left:4px;}
            QTreeWidget::item:selected {background:#EBF3FC;color:#1557A0;}
        """)
        for column in (1, 2, 3):
            self.preparation_tree.setColumnHidden(column, True)
        self.preparation_tree.setWordWrap(True)
        self.preparation_tree.itemClicked.connect(self._preparation_object_clicked)
        self.preparation_tree.itemActivated.connect(self._preparation_object_clicked)
        self.workbench_rail_layout.addWidget(self.preparation_tree, 1)

    def _build_preparation_overview(self):
        self.preparation_overview = QWidget()
        source = QVBoxLayout(self.preparation_overview)
        source.addWidget(_label("全线准备总览", heading=True))
        self.preparation_group = QWidget()
        layout = QVBoxLayout(self.preparation_group)
        layout.setContentsMargins(0, 0, 0, 0)
        self.preparation_status = ScopeSummary()
        self.preparation_status.filter_changed.connect(self._filter_parameter_overview)
        controls = QHBoxLayout()
        controls.addWidget(self.preparation_status, 1)
        self.preparation_scope_button = QPushButton("计量范围")
        self.preparation_scope_button.setProperty("sourceAction", True)
        self.preparation_scope_button.clicked.connect(lambda: self._guard(self._open_section_scope))
        controls.addWidget(self.preparation_scope_button)
        self.preparation_transition_button = QPushButton("连接段设置")
        self.preparation_transition_button.setProperty("sourceAction", True)
        self.preparation_transition_button.clicked.connect(lambda: self._guard(
            lambda: self._run_workspace_action(self.open_transition_connections)))
        controls.addWidget(self.preparation_transition_button)
        self.channel_batch_button = QPushButton("批量设置施工参数")
        self.channel_batch_button.setToolTip("选择同结构的渠道、暗涵、隧洞或闸室")
        self.channel_batch_button.clicked.connect(lambda: self._guard(self._open_channel_batch))
        controls.addWidget(self.channel_batch_button)
        support = QPushButton("边坡支护清单")
        support.clicked.connect(lambda: self._guard(self._open_support_list))
        controls.addWidget(support)
        layout.addLayout(controls)
        self.preparation_task_title = _label("待处理")
        layout.addWidget(self.preparation_task_title)
        self.preparation_tasks = PreparationActions()
        self.preparation_tasks.setObjectName("sectionPreparationTasks")
        self.preparation_tasks.action_requested.connect(self._dispatch_preparation_task)
        layout.addWidget(self.preparation_tasks)
        source.addWidget(self.preparation_group)
        tabs = QTabWidget()
        self.preparation_tabs = tabs
        self._pure_pipe_overview = None
        self.parameter_overview = _tree(("线路 / 建筑物", "结构", "桩号范围", "工作面 左/右 (m)", "开挖坡比 左/右", "状态"),
                                        "sectionParameterOverview")
        self.parameter_overview.itemActivated.connect(self._open_parameter_row)
        self.parameter_overview.setItemDelegateForColumn(5, StatusPillDelegate(self.parameter_overview))
        self.parameter_overview.setStyleSheet("QTreeWidget::item {min-height:24px;}")
        tabs.addTab(self.parameter_overview, "全线参数")
        tabs.addTab(self._build_pipe_overview(), "管道参数")
        tabs.currentChanged.connect(self._fit_parameter_table)
        source.addWidget(tabs, 1)
        self.section_views.addWidget(self.preparation_overview)

    def _show_preparation_overview(self):
        self._navigate_workflow(1, prepare=False)
        self.section_views.setCurrentWidget(self.preparation_overview)
        self._sync_workbench_navigation()
        return True

    def _open_channel_batch(self, source=None):
        from .channel_batch_parameters import ChannelBatchParametersDialog
        if self._require_applied_workspace():
            dialog = ChannelBatchParametersDialog(self._inputs, self, source=source)
            if dialog.exec():
                self._apply_channel_batch_changes(dialog.updated_inputs)

    def _open_support_list(self):
        from .slope_support_dialog import SlopeSupportDialog
        if self._require_applied_workspace():
            dialog = SlopeSupportDialog(self._inputs, self)
            if dialog.exec() and dialog.updated_inputs != self._inputs:
                self._apply_slope_support_changes(dialog.updated_inputs)

    def _open_parameter_row(self, item, _):
        key = item.data(0, Qt.UserRole)
        if key == "slope_support":
            self._guard(self._open_support_list)
        elif key:
            self._guard(lambda: self._open_section_preparation_item(*key))

    def _build_section_scope(self):
        scope = self.section_scope = QWidget()
        scope.setObjectName("sectionScope")
        layout = QVBoxLayout(scope)
        layout.setContentsMargins(8, 8, 8, 8)
        top = QHBoxLayout()
        top.addWidget(_label("计量范围", heading=True), 1)
        done = QPushButton("返回全线准备总览")
        done.clicked.connect(self._show_preparation_overview)
        top.addWidget(done)
        layout.addLayout(top)
        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("结构"))
        self.preparation_scope_filter = QComboBox()
        self.preparation_scope_filter.currentIndexChanged.connect(self._render_preparation_scope)
        self.preparation_scope_display = ChoiceDisplay(self.preparation_scope_filter)
        filter_row.addWidget(self.preparation_scope_display)
        filter_row.addStretch(1)
        self.preparation_scope_draft = _label("当前有未应用修改 · 可查看计量范围")
        self.preparation_scope_draft.hide()
        filter_row.addWidget(self.preparation_scope_draft)
        self.preparation_scope_actions = {}
        for enabled in (True, False):
            button = self.preparation_scope_actions[enabled] = QPushButton()
            button.clicked.connect(lambda _checked=False, value=enabled: self._guard(
                lambda: self._change_preparation_scope(self._visible_scope_parts(), value)))
            filter_row.addWidget(button)
        layout.addLayout(filter_row)
        self.preparation_scope_tree = _tree(("线路 / 建筑物", "结构", "桩号范围", "计量范围"), "sectionPreparationScope")
        self.preparation_scope_tree.itemChanged.connect(self._preparation_scope_change)
        layout.addWidget(self.preparation_scope_tree, 1)
        self.section_views.addWidget(scope)

    def _build_section_object_summary(self):
        from .object_workspace_header import ObjectWorkspaceHeader

        self.section_object_summary = QWidget()
        layout = QVBoxLayout(self.section_object_summary)
        layout.setContentsMargins(12, 9, 9, 6)
        layout.setSpacing(6)
        header = self.section_summary_header = ObjectWorkspaceHeader()
        self.section_object_name = header.title
        self.section_object_span = header.meta
        self.section_object_detail = _label("")
        self.section_bore_card = TrenchlessSectionCard()
        self.section_bore_card.save_requested.connect(lambda *values: self._guard(
            lambda: self._apply_trenchless_section(*values), notice="非开挖施工参数"))
        self.section_bore_card.source_requested.connect(lambda: self._guard(
            lambda: self._show_pipe_source(*self._bore_profile_target, exact=False)))
        self.section_bore_card.draft_changed.connect(self._workspace_draft_changed)
        self.section_object_action = QPushButton()
        self.section_object_action.clicked.connect(lambda: self._guard(self._open_section_summary_source))
        header.actions.addWidget(self.section_object_action)
        header.actions.addWidget(self.section_bore_card.profile_button)
        layout.addWidget(header)
        layout.addWidget(self.section_object_detail)
        layout.addWidget(self.section_bore_card)
        layout.addStretch(1)
        self.section_views.addWidget(self.section_object_summary)

    def _open_section_summary_source(self):
        if task := self._section_object_task:
            self._open_section_task(task)

    def _show_section_object_summary(self, row):
        self._workbench_object = (row.route_id, row.asset_id)
        self._bind_section_object_summary(row)
        self._navigate_workflow(1, prepare=False)
        self.section_views.setCurrentWidget(self.section_object_summary)
        self._sync_workbench_navigation()

    def _bind_section_object_summary(self, row):
        self.section_object_name.setText(row.name)
        self.section_object_span.setText(" · ".join(filter(None, (row.route_name, row.flow_section, row.span))))
        item = self._preparation_items.get((row.route_id, row.asset_id))
        status = item.text(3) if item is not None else row.structure
        state = item.data(0, STATUS_ROLE) if item is not None else row.status
        self.section_summary_header.set_status(status, {"pending": "warning", "ready": "success"}.get(state, "chip"))
        self.section_object_detail.setText(row.detail or row.structure)
        self._section_object_task = row.issues[0] if row.issues and not row.is_bore else None
        self.section_object_detail.setVisible(not row.is_bore)
        self.section_bore_card.setVisible(row.is_bore)
        self.section_bore_card.profile_button.setVisible(row.is_bore)
        self.section_object_action.setVisible(self._section_object_task is not None)
        if self._section_object_task:
            self.section_object_action.setText(self._section_object_task.action_label)
        if row.is_bore:
            self._bore_profile_target = self._profile_target_for_bore(row)
            missing = {trenchless_edit_key(bore, allow_incomplete=True) for _, bore in row.bore_sections
                       if bore.get("length_m") is None or "source_station_range" in bore}
            sources = {}
            if missing:
                for record in trenchless_exclusions(self._inputs):
                    key = trenchless_edit_key(record, allow_incomplete=True)
                    if key in missing:
                        sources[key] = record
            self.section_bore_card.set_section(row.bore_sections, excluded=row.status == "excluded",
                                               profile_available=self._bore_profile_target is not None,
                                               incomplete_sources=sources)

    def _trenchless_draft_row(self, key):
        return next((row for row in self._section_preparation().rows
                     if sum(bore.get("editable", True) and trenchless_edit_key(bore, allow_incomplete=True) == key
                            for _, bore in row.bore_sections) == 1), None)

    def _pending_trenchless_edit(self):
        card = self.section_bore_card
        key = card.first_unapplied_edit()
        if key is not None and self._trenchless_draft_row(key) is None:
            keys = {trenchless_edit_key(bore, allow_incomplete=True) for row in self._section_preparation().rows
                    for _, bore in row.bore_sections}
            card.retain_drafts({item for item in keys if item is not None and self._trenchless_draft_row(item)})
            key = card.first_unapplied_edit()
        return key

    @records_edit("应用非开挖修改")
    def _apply_trenchless_section(self, key, diameter, clearance, nominal=None, stations=None):
        updated = update_trenchless_section(self._inputs, key,
            bore_diameter_override_m=diameter, radial_clearance_m=clearance,
            nominal_override_m=nominal, station_range=stations)
        if updated is not self._inputs:
            self._inputs = updated
            self._invalidate()
            self._refresh_assets()
            self._rebase_auxiliary_draft()
        self.section_bore_card.accept_edit(key)

    def _section_preparation(self):
        channel_name = getattr(self, "_source_channel_name", "")
        if (self._preparation_snapshot is None or self._preparation_inputs is not self._inputs
                or self._preparation_channel_name != channel_name or getattr(self,"_snapshot_terrain",None) is not self._tin):
            self._snapshot_terrain = self._tin
            self._preparation_snapshot = preparation_snapshot(self._inputs, channel_name=channel_name, terrain=self._tin)
            self._preparation_inputs = self._inputs
            self._preparation_channel_name = channel_name
        return self._preparation_snapshot

    def _refresh_section_preparation(self, readiness=None):
        if not hasattr(self, "preparation_scope_tree"):
            return
        readiness = readiness or self._workbench_readiness()
        snapshot = readiness.snapshot
        has_connections = bool(self._inputs.get("transition_candidates"))
        self.preparation_transition_button.setVisible(has_connections)
        previous = self._rendered_preparation
        pipe_groups_changed = self._rendered_pipe_groups is not self._pipe_construction_groups
        if previous is None or snapshot is not previous.snapshot or pipe_groups_changed:
            self._render_preparation_objects(snapshot)
            if self.section_views.currentWidget() is self.section_object_summary:
                row = next((item for item in snapshot.rows
                            if (item.route_id, item.asset_id) == self._workbench_object), None)
                if row is not None and row.is_bore:
                    self._bind_section_object_summary(row)
        draft_members = frozenset(self._draft_member_keys()) if readiness.has_draft else frozenset()
        drafts_changed = self._rendered_draft_members != draft_members
        self._rendered_draft_members = draft_members
        if readiness is not previous or pipe_groups_changed or drafts_changed:
            self._refresh_pipe_overview(readiness)
        if readiness is not previous or pipe_groups_changed or drafts_changed:
            self._refresh_preparation_object_descriptions(readiness)
        if (previous is None or snapshot is not previous.snapshot or pipe_groups_changed or drafts_changed
                or (readiness.terrain_ready, readiness.design_stale) != (previous.terrain_ready, previous.design_stale)):
            self._render_parameter_overview(readiness)
        draft_label = self._workbench_draft_label() if readiness.has_draft else ""
        if readiness is not previous or draft_label != self._rendered_draft_label:
            self._render_source_preparation(readiness, draft_label)
        if self.section_views.currentWidget() is self.section_scope and (
                self._scope_snapshot is not snapshot or readiness.has_draft != self._scope_has_draft):
            self._render_preparation_scope()

    def _render_source_preparation(self, readiness, draft_label):
        snapshot = readiness.snapshot
        self.preparation_status.set_readiness(readiness)
        self.preparation_scope_button.setEnabled(any(row.parts for row in snapshot.rows))
        self._rendered_preparation = readiness
        self._rendered_draft_label = draft_label
        has_tasks = bool(draft_label or snapshot.tasks)
        self.preparation_tasks.set_tasks(snapshot.tasks, draft_label)
        self.preparation_task_title.setVisible(has_tasks)
        pending_connections = sum(task.action == "transition" for task in snapshot.tasks)
        count = len(self._inputs.get("transition_candidates", ()))
        self.preparation_transition_button.setText(f"连接段设置（{count}）")
        self.preparation_transition_button.setToolTip(f"全线连接段台账，共 {count} 段，其中 {pending_connections} 段待设置")

    def _render_parameter_overview(self, readiness):
        tree = self.parameter_overview
        tree.clear()
        assets = {(route_identity(owner), str(asset.get("asset_id"))): asset for owner, asset in self._all_assets()}
        from .channel_batch_parameters import supports_batch_parameters
        has_channels = any(supports_batch_parameters(a) for a in assets.values())
        self.channel_batch_button.setEnabled(has_channels)
        self.channel_batch_button.setVisible(has_channels)
        pure_pipe = bool(self._pipe_construction_groups) and not self._inputs.get("transition_candidates") and all(
            is_pressure_cover_asset(asset) or trenchless_method(asset) for asset in assets.values())
        self.preparation_tabs.setTabVisible(self.preparation_tabs.indexOf(self.pipe_overview), bool(self._pipe_construction_groups))
        if self._pure_pipe_overview != pure_pipe:
            self.preparation_tabs.setCurrentWidget(self.pipe_overview if pure_pipe else self.parameter_overview)
            self._pure_pipe_overview = pure_pipe
        show_route = len({entry.row.route_name for entry in readiness.rows}) > 1
        tree.headerItem().setText(0, "线路 / 建筑物" if show_route else "建筑物")
        tree.headerItem().setText(3, "关键施工参数")
        tree.setColumnHidden(4, True)
        for entry in readiness.rows:
            row = entry.row
            reasons = dict(entry.schedule_reasons)
            for part in row.parts or (None,):
                key = row.route_id, part.asset_id if part else row.asset_id
                asset = assets.get(key) or {}
                span = part.span if part else row.span
                if (part.status if part else row.status) == "excluded":
                    status = "不计"
                elif readiness.design_stale:
                    status = "待更新设计"
                elif span in entry.terrain_spans:
                    status = "待补地形"
                elif span in entry.pending_spans:
                    status = "待补"
                else:
                    status = "可算"
                state = {"可算": "ready", "不计": "excluded"}.get(status, "pending")
                if asset.get("section_type") in AQUEDUCT_TYPES:
                    left, right, configuration = aqueduct_overview(asset, issues=row.issues)
                    if status == "可算":
                        status = configuration
                    elif status == "待补":
                        status = configuration if configuration == "排架待刷新" else "待补参数"
                else:
                    left = paired_values(asset.get("construction") or {}, "working_space")
                    right = excavation_slope_text(asset)
                if asset.get("section_type") in AQUEDUCT_TYPES:
                    summary = f"{left} · {right}"
                elif row.is_bore:
                    bore = next((value for part_span, value in row.bore_sections if part_span == span), {})
                    diameter = bore.get("bore_diameter_m")
                    summary = f"洞径 {diameter:g} m" if isinstance(diameter, (int, float)) else "待补施工洞径"
                elif is_sluice_gate(asset):
                    length = (asset.get("construction") or {}).get("gate_length")
                    width = (asset.get("section") or {}).get("inner_width")
                    summary = " · ".join(f"{title} {value:g} m" for title, value in
                                        (("闸长", length), ("净宽", width)) if isinstance(value, (int, float))) or "待补闸室尺寸"
                elif "隧洞" in row.structure:
                    construction = asset.get("construction") or {}
                    section = asset.get("section") or {}
                    rock = construction.get("rock_class") or section.get("rock_class")
                    lining = section.get("lining_thickness", construction.get("lining_thickness"))
                    summary = " · ".join(filter(None, (f"{str(rock).removesuffix('类').strip()}类围岩" if rock else "",
                              f"衬砌厚 {lining:g} m" if isinstance(lining, (int, float)) else ""))) or "待补围岩或衬砌"
                else:
                    summary = " · ".join(label + " " + value for label, value in
                                        (("工作面", left), ("坡比", right)) if value and value.strip(" —/")) or row.detail or "待补施工参数"
                if row.transition_state and row.transition_state != status:
                    status = f"{row.transition_state} · {status}"
                item = QTreeWidgetItem(tree, [f"{row.route_name} / {row.name}" if show_route else row.name, row.structure,
                    span, summary, right, status])
                item.setToolTip(0, f"{row.route_name} / {row.name} · {span}")
                if key in self._rendered_draft_members or (row.route_id, row.asset_id) in self._rendered_draft_members:
                    item.setText(5, "未应用")
                    item.setData(5, SCOPE_REMINDER_ROLE, True)
                item.setToolTip(5, reasons.get(span, status))
                item.setData(0, Qt.UserRole, key)
                item.setData(5, STATUS_ROLE, state)
                if status in {"仅槽身·待配下部", "下部范围待核"}:
                    item.setData(5, SCOPE_REMINDER_ROLE, True)
        for reason in readiness.pending_support:
            item = QTreeWidgetItem(tree, ["未归属的坡面支护", "坡面支护", "—", "—", "—", "待补"])
            item.setData(0, Qt.UserRole, "slope_support")
            item.setToolTip(0, reason)
            item.setToolTip(5, reason)
            item.setData(5, STATUS_ROLE, "pending")
        self._filter_parameter_overview(self.preparation_status.active_filter)

    def _filter_parameter_overview(self, state):
        table = self.parameter_overview
        for index in range(table.topLevelItemCount()):
            item = table.topLevelItem(index)
            show = not state or item.data(5, STATUS_ROLE) == state
            item.setHidden(not show)
        self.pipe_overview.filter_status(state)
        self._fit_parameter_table()

    def _fit_parameter_table(self, *_):
        if self.preparation_tabs.currentWidget() is self.pipe_overview:
            self.pipe_overview.refresh_layout()

    def _refresh_preparation_object_descriptions(self, readiness):
        assets = {(route_identity(owner), str(a.get("asset_id"))): a for owner, a in self._all_assets()}
        descriptions = {"ready": "可算", "partial": "部分区段可算", "pending": "待补资料", "excluded": "本次不计"}
        for entry in readiness.rows:
            row = entry.row
            item = self._preparation_items.get((row.route_id, row.asset_id))
            if item is None:
                continue
            description = descriptions[entry.status]
            if entry.status != "excluded" and readiness.design_stale:
                description = "待更新水面线成果"
            elif entry.awaiting_terrain:
                description += "，待补地形"
            item.setData(0, Qt.AccessibleDescriptionRole, description)
            configurations = [aqueduct_overview(a, issues=row.issues)[2] for part in row.parts if part.enabled
                              and (a := assets.get((row.route_id, part.asset_id), {})).get("section_type") in AQUEDUCT_TYPES]
            configuration = next((s for s in configurations if s != "可算"), "")
            from .workbench_readiness import object_readiness_badge
            label, role = object_readiness_badge((entry,),design_stale=readiness.design_stale,configuration=configuration)
            if configuration:
                description = label
                item.setData(0, Qt.AccessibleDescriptionRole, description)
            has_draft = bool(self._rendered_draft_members.intersection(
                {(row.route_id, row.asset_id), *((row.route_id, part.asset_id) for part in row.parts)}))
            if has_draft:
                label, role = "未应用", "warning"
                description = f"{description}，有未应用修改"
                item.setData(0, Qt.AccessibleDescriptionRole, description)
            badge_label = label
            if row.transition_state:
                label = (f"{row.transition_state} · {label}" if row.parts and label not in {"可算", "本次不计"}
                         else row.transition_state)
                if not has_draft:
                    badge_label = row.transition_state
            item.setData(0, _BADGE_ROLE, badge_label)
            item.setText(3, label)
            state = "pending" if entry.pending_spans else "ready" if entry.ready_spans else "excluded"
            item.setData(0, STATUS_ROLE, state)
            item.setData(0, SCOPE_REMINDER_ROLE, has_draft or label in {"仅槽身·待配下部", "下部范围待核"})
            if (self.section_views.currentWidget() is self.section_object_summary
                    and self._workbench_object == (row.route_id, row.asset_id)):
                self.section_summary_header.set_status(label, role)
            details = dict.fromkeys((row.flow_section, item.data(0, _PROFILE_DETAILS_ROLE), description,
                                     row.detail, *(reason for _, reason in entry.schedule_reasons)))
            item.setToolTip(0, "\n".join(filter(None, (f"{row.route_name} · {row.name} · {row.span}", *details))))
            for index in range(item.childCount()):
                child = item.child(index)
                span = child.text(2)
                child_draft = child.data(0, Qt.UserRole) in self._rendered_draft_members
                child.setData(0, _BADGE_ROLE, "未应用" if child_draft else "")
                child.setData(0, SCOPE_REMINDER_ROLE, child_draft)
                child.setData(0, STATUS_ROLE, "pending" if span in entry.pending_spans else
                              "excluded" if span in entry.excluded_spans else "ready")
        for node in self._preparation_pipe_special_items.values():
            if node.data(0, _PIPE_OBJECT_ROLE):
                states = {node.child(i).data(0, STATUS_ROLE) for i in range(node.childCount())}
                state = "pending" if "pending" in states else "ready" if "ready" in states else "excluded"
                node.setData(0, STATUS_ROLE, state)
                children = [node.child(i).data(0, _BADGE_ROLE) for i in range(node.childCount())]
                node.setData(0, SCOPE_REMINDER_ROLE, "未应用" in children)
                node.setData(0,_BADGE_ROLE,"未应用" if "未应用" in children else children[0] if children and len(set(children)) == 1 else "部分可算"
                             if "ready" in states else "待补参数")
        self.object_all.setText(f"对象 {len(readiness.rows)}")
        self.object_pending.setText(f"待补 {sum(bool(entry.pending_spans) for entry in readiness.rows)}")
        self._filter_preparation_objects()

    def _filter_preparation_objects(self):
        pending_only = self.object_pending.isChecked()

        query = self.object_search.text().strip().casefold()
        shape = self.object_type.currentData()
        filtered = pending_only or query or shape or self.hide_estimates.isChecked()

        def visit(item, matched_parent=False):
            matched = matched_parent or query in (item.text(0) + " " + item.text(2) + " " + item.toolTip(0)).casefold()
            children = [visit(item.child(i), matched) for i in range(item.childCount())]
            visible = (matched and (not shape or item.text(1) == shape)
                       and (not pending_only or item.data(0, STATUS_ROLE) == "pending")
                       and not (self.hide_estimates.isChecked() and item.text(3).startswith("默认估算")))
            if children and not item.data(0, Qt.UserRole):
                visible = False
            visible = visible or any(children)
            item.setHidden(not visible)
            if filtered and any(children):
                item.setExpanded(True)
            return visible

        for index in range(self.preparation_tree.topLevelItemCount()):
            visit(self.preparation_tree.topLevelItem(index))

    def _render_preparation_objects(self, snapshot):
        tree = self.preparation_tree
        selected = self.object_type.currentData()
        with QSignalBlocker(self.object_type):
            self.object_type.clear()
            self.object_type.addItem("全部结构", "")
            for shape in sorted({row.structure for row in snapshot.rows if row.structure}):
                self.object_type.addItem(shape, shape)
            self.object_type.setCurrentIndex(max(0, self.object_type.findData(selected)))
        self._rendered_pipe_groups = self._pipe_construction_groups
        scroll = tree.verticalScrollBar().value()
        collapsed = {item.data(0, Qt.UserRole + 1)
                     for row in range(tree.topLevelItemCount())
                     if not (item := tree.topLevelItem(row)).isExpanded()}
        collapsed_parts = {item.data(0, Qt.UserRole)
                           for item in self._preparation_items.values()
                           if item.childCount() and not item.isExpanded()}
        collapsed_pipes = {scope for scope, item in self._preparation_pipe_special_items.items()
                           if item.data(0, _PIPE_OBJECT_ROLE) and not item.isExpanded()}
        tree.clear()
        self._preparation_items = {}
        self._preparation_pipe_special_items = {}
        self._preparation_pipe_profile_items = {}
        self._preparation_channel_profile_items = {}
        parents = {}
        from .pipe_profile_sources import profile_scope_details, profile_source_badge, profile_source_details
        names = {"ready": "可算", "pending": "待补", "excluded": "本次不计"}
        grouped = {}
        pipe_for = {}
        for row in snapshot.rows:
            entry = self._pipe_entry(row.route_id, row.asset_id)
            if entry and entry[2].get("kind") != "culvert" and not row.transition_id:
                pipe_for[row.route_id, row.asset_id] = entry[0]
                grouped.setdefault(entry[0], []).append(row)
        # A bore belongs to a pipeline only when its range lies within one
        # continuous pipeline on the same displayed route.
        for row in snapshot.rows:
            if not row.is_bore or row.start is None or not row.bore_sections:
                continue
            end = row.bore_sections[-1][1].get("station_end")
            if end is None:
                continue
            matches = []
            for scope, rows in grouped.items():
                if rows[0].route_group != row.route_group:
                    continue
                members = self._pipe_construction_groups[scope]
                starts = [a["station_start"] for _, a in members if a.get("station_start") is not None]
                ends = [a["station_end"] for _, a in members if a.get("station_end") is not None]
                if starts and ends and (min(starts) <= row.start and end <= max(ends)
                        or abs(min(starts) - end) < 1e-6 or abs(max(ends) - row.start) < 1e-6):
                    matches.append(scope)
            if len(matches) == 1:
                pipe_for[row.route_id, row.asset_id] = matches[0]
                grouped[matches[0]].append(row)
        pipe_nodes = {}
        part_nodes = {}
        open_cut_numbers = {}
        pipe_name_counts = Counter((scope, row.name) for scope, members in grouped.items() for row in members)
        for row in snapshot.rows:
            group = row.route_group or row.route_name
            parent = parents.get(group)
            if parent is None:
                parent = QTreeWidgetItem(tree, [row.route_name])
                parent.setFirstColumnSpanned(True)
                parent.setFlags(parent.flags() & ~Qt.ItemIsSelectable)
                parent.setData(0, Qt.UserRole + 1, group)
                parent.setForeground(0, QBrush(QColor("#536478")))
                parents[group] = parent
                if channel := self._channel_profile_groups.get(group):
                    self._preparation_channel_profile_items[group] = self._pipe_scope_item(
                        parent, "设计纵断面", "", (channel.name, channel.span), _CHANNEL_PROFILE_SCOPE_ROLE, group)
            key = row.route_id, row.asset_id
            scope = pipe_for.get(key)
            entry = self._pipe_entry(*key)
            badge = profile_source_badge(entry[2]) if entry and not row.transition_id else ""
            caption = "⇄ " + row.name if row.transition_id else row.name
            status = row.transition_state or names[row.status]
            if scope is not None and len(grouped[scope]) > 1:
                if scope not in pipe_nodes:
                    name, span = self._pipe_special_labels(scope)
                    sources = profile_scope_details(self._pipe_construction_groups[scope])
                    node = pipe_nodes[scope] = QTreeWidgetItem(parent, [name, row.structure, span])
                    node.setToolTip(0, f"{name} · {span}\n{sources}")
                    node.setData(0, _PIPE_OBJECT_ROLE, scope)
                parent = pipe_nodes[scope]
                if not row.is_bore:
                    open_cut_numbers[scope] = open_cut_numbers.get(scope, 0) + 1
                    if row.name == parent.text(0) or pipe_name_counts[scope, row.name] > 1:
                        caption = f"明挖管段 {open_cut_numbers[scope]}"
            item = QTreeWidgetItem(parent, [caption, row.structure, row.span, status])
            item.setData(0, _PROFILE_SOURCE_ROLE, badge)
            if badge:
                item.setData(0, _PROFILE_DETAILS_ROLE, profile_source_details(entry[2]))
            item.setData(0, _BADGE_ROLE, status)
            item.setData(0, Qt.AccessibleTextRole, f"{caption} {row.span}")
            item.setData(0, Qt.AccessibleDescriptionRole, status)
            hint = f"{row.route_name} · {caption}\n{row.span} · {row.detail or status}"
            item.setToolTip(0, hint + "\n" + item.data(0, _PROFILE_DETAILS_ROLE) if badge else hint)
            if row.transition_id:
                item.setForeground(0, QBrush(QColor("#956019" if status == "待设置" else "#476878")))
            item.setData(0, Qt.UserRole, key)
            self._preparation_items[key] = item
            if scope is not None:
                self._preparation_pipe_special_items[scope] = pipe_nodes.get(scope, item)
                if source := self._pipe_source_entry(*key):
                    self._preparation_pipe_profile_items[source[0]] = pipe_nodes.get(scope, item)
            for part_index, part in enumerate(row.parts, 1):
                part_key = row.route_id, part.asset_id
                if part_key != key and self._is_exact_pipe_source_member(part_key):
                    child = QTreeWidgetItem(item, [f"明挖管段 {part_index}", row.structure, part.span, names[part.status]])
                    child.setData(0, Qt.UserRole, part_key)
                    child_hint = f"{row.name} · {part.span}"
                    if source := self._pipe_entry(*part_key):
                        child.setData(0, _PROFILE_SOURCE_ROLE, profile_source_badge(source[2]))
                        child_hint += "\n" + profile_source_details(source[2])
                    child.setToolTip(0, child_hint)
                    self._preparation_items[part_key] = child
                else:
                    self._preparation_items.setdefault(part_key, item)
            if item.childCount():
                part_nodes[key] = item
        for key, parent in parents.items():
            parent.setExpanded(key not in collapsed)
        self._sync_workbench_navigation()
        # Restoring the selection can expand its ancestors.
        for scope, node in pipe_nodes.items():
            node.setExpanded(scope not in collapsed_pipes)
        for key, item in part_nodes.items():
            item.setExpanded(key not in collapsed_parts)
        tree.verticalScrollBar().setValue(scroll)

    @staticmethod
    def _pipe_scope_item(parent, title, structure, labels, role, scope):
        name, span = labels
        item = QTreeWidgetItem(parent, [title, structure, span])
        item.setData(0, role, scope)
        item.setData(0, Qt.AccessibleTextRole, f"{name} 全线{title} {span}")
        item.setToolTip(0, f"{name} · 全线{title}\n{span}")
        return item

    def _select_preparation_object(self, key, *, view=None):
        items = self._preparation_items
        if view in (self.pipe_special_page, self.pipe_page) and self._pipe_whole_object:
            items = self._preparation_pipe_special_items
            key = self._pipe_key
        elif view is self.pipe_profile_page and self._pipe_whole_object:
            items = self._preparation_pipe_profile_items
        elif view is self.route_profile_page:
            items = self._preparation_channel_profile_items
        item = items.get(key)
        if item is not self.preparation_tree.currentItem():
            if item is not None:
                if item.isHidden():
                    if self.object_pending.isChecked():
                        self.object_all.setChecked(True)
                    if self.object_search.text().strip():
                        self.object_search.clear()
                    if self.object_type.currentIndex() > 0:
                        self.object_type.setCurrentIndex(0)
                    if self.hide_estimates.isChecked() and item.text(3).startswith("默认估算"):
                        self.hide_estimates.setChecked(False)
                    self._filter_preparation_objects()
                parent = item.parent()
                while parent is not None:
                    parent.setExpanded(True)
                    parent = parent.parent()
            self.preparation_tree.setCurrentItem(item)

    def _preparation_object_clicked(self, item, _column):
        if scope := item.data(0, _PIPE_OBJECT_ROLE):
            QTimer.singleShot(0, self, lambda: self._guard(lambda: self._show_pipe_object(tuple(scope))))
        elif scope := item.data(0, _CHANNEL_PROFILE_SCOPE_ROLE):
            QTimer.singleShot(0, self, lambda: self._guard(lambda: self._show_channel_profile(scope)))
        elif key := item.data(0, Qt.UserRole):
            QTimer.singleShot(0, self, lambda: self._guard(lambda: self._open_section_preparation_item(*key)))

    def _preparation_task_clicked(self, item, _column):
        self._dispatch_preparation_task(item.data(0, Qt.UserRole))

    def _dispatch_preparation_task(self, task):
        if task == "draft":
            self._queue_preparation_navigation(self._draft_controls)
        elif isinstance(task, PreparationTask):
            self._queue_preparation_navigation(lambda: self._open_section_task(task))

    def _queue_preparation_navigation(self, callback):
        def open_after_item_signal():
            self._guard(callback)
        QTimer.singleShot(0, self, open_after_item_signal)

    def _open_section_scope(self):
        self._navigate_workflow(1, prepare=False)
        self.section_views.setCurrentWidget(self.section_scope)
        self._render_preparation_scope()

    def _scope_rows(self):
        selected = self.preparation_scope_filter.currentData()
        return tuple(row for row in self._section_preparation().rows
                     if row.parts and (selected is None or row.structure == selected))

    def _render_preparation_scope(self, *_):
        tree = self.preparation_scope_tree
        self._scope_snapshot = self._section_preparation()
        self._scope_has_draft = self._workspace_has_draft()
        self.preparation_scope_draft.setVisible(self._scope_has_draft)
        selected = (self.preparation_scope_filter.currentData()
                    if self.preparation_scope_filter.count() > 1 else None)
        structures = sorted({row.structure for row in self._scope_snapshot.rows if row.parts})
        with QSignalBlocker(self.preparation_scope_filter):
            self.preparation_scope_filter.clear()
            if len(structures) != 1:
                self.preparation_scope_filter.addItem("全部结构", None)
            for structure in structures:
                self.preparation_scope_filter.addItem(structure, structure)
            self.preparation_scope_filter.setCurrentIndex(max(0, self.preparation_scope_filter.findData(selected)))
        self.preparation_scope_display.refresh()
        scroll = tree.verticalScrollBar().value()
        visible_parts = [part for row in self._scope_rows() for part in row.parts if part.editable]
        for enabled, button in self.preparation_scope_actions.items():
            count = sum(part.enabled != enabled for part in visible_parts)
            button.setText(f"{'纳入' if enabled else '排除'}所列区段（{count}）")
            button.setVisible(bool(count))
            button.setEnabled(bool(count))
        with QSignalBlocker(tree):
            tree.clear()
            for row in self._scope_rows():
                for part in row.parts:
                    state = "已排除" if not part.enabled else "已勾选 · 当前不计" if part.status == "excluded" else "已纳入"
                    item = QTreeWidgetItem(tree, [f"{row.route_name} / {row.name}", row.structure, part.span, state])
                    if part.editable:
                        item.setCheckState(0, Qt.Checked if part.enabled else Qt.Unchecked)
                        item.setData(0, Qt.UserRole, (row.route_id, part.asset_id))
        tree.verticalScrollBar().setValue(scroll)

    def _visible_scope_parts(self):
        return {(row.route_id, part.asset_id) for row in self._scope_rows()
                for part in row.parts if part.editable}

    def _preparation_scope_change(self, item, _column):
        key = item.data(0, Qt.UserRole)
        if key:
            enabled = item.checkState(0) == Qt.Checked
            # The scope refresh replaces tree items. Defer until Qt finishes
            # dispatching the item's check-state change.
            QTimer.singleShot(0, self, lambda: self._guard(lambda: self._change_preparation_scope({key}, enabled)))

    @records_edit("调整计量范围")
    def _change_preparation_scope(self, keys, enabled):
        if not self._require_applied_workspace():
            self._render_preparation_scope()
            return
        # A deliberate selection edit uses the same pre-recalculation source
        # ranges as the scope page, including previously auto-skipped spans.
        source = restore_workbench_automatic_ranges(self._inputs)
        parts = [(route_identity(network), asset) for network in source.get("networks", ())
                 for asset in network.get("assets", ())]
        parts.extend(("", asset) for asset in source.get("pits", ()))
        selected = [asset for route, asset in parts
                    if (route, str(asset.get("asset_id"))) in keys and asset.get("enabled", True) != enabled]
        if not selected:
            return
        if not enabled and len(selected) >= 5:
            from .aqueduct_widgets import confirm_aqueduct_change
            if not confirm_aqueduct_change(self, "调整计量范围", f"本次排除所列 {len(selected)} 段？", "排除区段"):
                self._render_preparation_scope()
                return
        if source is not self._inputs:
            self._inputs = source
        self._apply_inclusion(selected, enabled)

    def _open_section_task(self, task):
        self._open_section_preparation_item(task.route_id, task.asset_id, action=task.action, field=task.field)
        if task.action == "source":
            self._show_workflow_hint("design", f"{task.route_name} · {task.name} · {task.span}：{task.message}。核对线路设计资料后重新读取工程成果。")

    def _open_section_preparation_item(self, route_id, asset_id, *, action=None, field=None):
        if (row := self._gate_entry(route_id, asset_id)) is not None:
            self._show_gate_section(*row, field=field)
            return
        if action in {None, "bore_source", "transition"}:
            row = next((row for row in self._section_preparation().rows if row.route_id == route_id
                        and (row.asset_id == asset_id or any(part.asset_id == asset_id for part in row.parts))), None)
            if row and row.transition_id and (action == "transition" or not row.parts or row.transition_state in {"待设置", "不计"}):
                self._show_connection_editor(row.transition_id)
                return
            if row and row.is_bore:
                self._show_section_object_summary(row)
                return
            if row and not row.is_bore and row.issues and (row.issues[0].action == "transition"
                    or row.parts and all(part.span == "桩号待补" for part in row.parts)):
                action = row.issues[0].action
            if row and action is None and (not row.parts or row.is_bore):
                self._show_section_object_summary(row)
                return
        if action == "transition":
            self._show_connection_editor(asset_id)
            return
        if action == "special_materials":
            self._show_pipe_specials(route_id, asset_id)
            return
        if action == "profile":
            selection = route_id, asset_id
            if source := self._pipe_source_entry(*selection):
                exact = self._is_exact_pipe_source_member(selection) or source[2].get("pipe_profile_choice") == "pending_gap"
                self._show_pipe_source(*selection, exact=exact)
                return
        if action in {"source", "bore_source"}:
            if self._navigate_workflow(0, prepare=False):
                self._focus_design_source()
            return
        entry = self._pipe_entry(route_id, asset_id)
        if entry and entry[2].get("kind") != "culvert" and action in {None, "parameters", "profile"}:
            if action is None and self._pipe_source_entry(route_id, asset_id):
                from .pipe_profile_sources import _profile_mode
                if _profile_mode(entry[2]) in {"", "pending", "mismatch", "water_parts", "pending_gap"}:
                    exact = self._is_exact_pipe_source_member((route_id, asset_id)) or entry[2].get("pipe_profile_choice") == "pending_gap"
                    self._show_pipe_source(route_id, asset_id, exact=exact)
                    return
            if not self._show_pipe_segments(route_id, asset_id):
                return
            if action is None:
                return
            if action == "parameters" and field and self.pipe_general.focus_parameter(
                    field, station=entry[2].get("station_start")):
                return
            if self._select_pipe_table_row(profile_key(entry[1], entry[2])):
                if action == "profile":
                    self.import_profile()
                else:
                    self.edit_parameters()
            return
        self._section_open_request = (route_id, asset_id, action, field)
        self._workbench_object = (route_id, asset_id)
        self._show_section_detail()
        self._sync_workbench_navigation()
        self._ensure_section_workspace()

    def _show_section_detail(self):
        self._navigate_workflow(1, prepare=False)
        self.section_views.setCurrentWidget(self.section_scroll)

    def _apply_section_open_request(self, editor):
        if self._section_open_request is None:
            return
        route_id, asset_id, action, field = self._section_open_request
        self._section_open_request = None
        if not editor.select_asset(asset_id, route_id=route_id, drafts=self._section_drafts):
            self._workbench_object = (editor.selected_route_id(), editor.selected_asset_id())
            self._sync_workbench_navigation()
            if not editor.has_pending_draft():
                self._set_workspace_status("当前对象的设计区段待核对。")
            return
        self._set_workspace_status("")
        self._select_workspace_asset()
        if action is None:
            editor.open_inline_parameters()
        else:
            editor.set_inspection_mode(False)
        if action=="aqueduct_frames":
            editor._restore_aqueduct_component("columns")
        elif action == "profile":
            self.other_profile_button.setFocus()
            self._run_workspace_action(self.import_profile, select_asset=True)
        elif action == "parameters" and not editor.focus_parameter(field):
            self._run_workspace_action(self.edit_parameters, select_asset=True)
