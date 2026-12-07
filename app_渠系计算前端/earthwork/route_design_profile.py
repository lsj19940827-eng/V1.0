"""Whole-line design and terrain profiles with co-located pipe source settings."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import QComboBox, QPushButton, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from 土石方计算.services.batch_cover_profiles import is_pressure_cover_asset
from 土石方计算.services.design_profiles import clip_design_profile, normalize_design_profile, pipe_axis_profile
from 土石方计算.services.earthwork_scope import (
    _number, trenchless_design_profile, trenchless_exclusions, trenchless_intersections, trenchless_method,
)
from 土石方计算.services.section_scheme_bindings import format_station
from 土石方计算.services.section_geometry import pipe_specs
from 土石方计算.services.transition_connections import connection_state_label

from .pipe_design_preview import ProfilePreviewPane, ProfilePreviewSeries


def _span(start, end):
    left, right = _number(start), _number(end)
    if left is not None and right is not None and right > left:
        return left, right
    return None


def _asset_span(asset):
    return _span(asset.get("station_start"), asset.get("station_end"))


def _profile_in_span(source, span, *, reference=None):
    try:
        profile = normalize_design_profile(source, reference=reference)
        start = max(span[0], profile["station_start"])
        end = min(span[1], profile["station_end"])
        if end <= start:
            return None
        if (start, end) == (profile["station_start"], profile["station_end"]):
            return profile
        return clip_design_profile(profile, start, end)
    except (ValueError, TypeError, KeyError, IndexError, AttributeError):
        return None


def _design_axis(asset, profile):
    if profile["reference"] == "pipe_axis":
        return profile
    try:
        first = pipe_specs(asset.get("section") or {})[0]
        radius = first["outer_diameter"] / 2
        return pipe_axis_profile({**asset, "design_profile": profile}, radius, radius)
    except (ValueError, TypeError, KeyError, IndexError):
        # The source reference is still available when pipe dimensions are pending.
        return profile


@dataclass(frozen=True, slots=True)
class ChannelProfileGroup:
    name: str
    station_prefix: str
    station_bounds: tuple[float, float]
    members: tuple
    bores: tuple
    alignments: tuple
    connections: tuple

    @property
    def span(self):
        start, end = self.station_bounds
        return f"{format_station(start, self.station_prefix, fixed_precision=True)} ～ {format_station(end, self.station_prefix, fixed_precision=True)}"

    def read_profiles(self):
        for series in self.read_series():
            yield series.profile

    def read_series(self):
        for _, asset in self.members:
            if asset.get("pipe_profile_choice") == "pending_gap" or trenchless_method(asset):
                continue
            start, end = _asset_span(asset)
            selected = asset.get("design_profile")
            reference = selected.get("reference") if isinstance(selected, dict) else None
            if reference is None:
                reference = (asset.get("alignment") or {}).get("elevation_reference")
            profile = _profile_in_span(asset, (start, end), reference=reference)
            if profile is not None:
                if is_pressure_cover_asset(asset):
                    role = "cover" if asset.get("axis_source") == "terrain_and_user_cover_depth" else "pipe"
                    profile = _design_axis(asset, profile)
                else:
                    role = {"open_channel": "channel", "aqueduct": "aqueduct", "tunnel": "tunnel",
                            "culvert": "culvert", "siphon": "pipe"}.get(asset.get("kind"), "")
                yield ProfilePreviewSeries(profile, role, asset)
        for bore in self.bores:
            span = _asset_span(bore)
            original = bore.get("original_asset_snapshot") or bore
            source = trenchless_design_profile(bore)
            if span is not None and source:
                clipped = max(self.station_bounds[0], span[0]), min(self.station_bounds[1], span[1])
                profile = _profile_in_span(source, clipped)
                if profile is not None:
                    yield ProfilePreviewSeries(_design_axis(original, profile), "trenchless")

    def boundaries(self):
        from .section_preparation import building_display_name
        rows = [(start, end, building_display_name(asset)) for _, asset in self.members
                if (span := _asset_span(asset)) for start, end in (span,)]
        rows.extend((start, end, bore.get("construction_method") or bore.get("name") or "非开挖")
                    for bore in self.bores if (span := _asset_span(bore)) for start, end in (span,))
        rows.extend((*_asset_span(candidate), candidate.get("name") or "连接段") for candidate in self.connections)
        boundaries = {end: f"{name}终点" for _, end, name in rows}
        for start, end, name in sorted(rows):
            boundaries[start] = name
        return tuple((station, f"{format_station(station, self.station_prefix, fixed_precision=True)} {name}".strip())
                     for station, name in sorted(boundaries.items()))


def channel_profile_groups(inputs, displayed_routes):
    """Return one full-line preview of each displayed route.

    The application's displayed route IDs identify related network slices. A design
    profile is clipped to its existing asset interval, so missing portions stay gaps.
    """
    from .section_preparation import route_identity

    networks_by_group = defaultdict(list)
    bore_routes = dict(displayed_routes)
    for network in inputs.get("networks", ()):
        route = displayed_routes.get(route_identity(network))
        if route is not None:
            group, name = route
            networks_by_group[group].append((network, name))
            source_id = network.get("route_id") or network.get("source_identity") or network.get("network_id")
            if source_id:
                bore_routes.setdefault(str(source_id), route)
    all_bores = trenchless_exclusions(inputs)
    bores_by_group = defaultdict(list)
    for bore in all_bores:
        route_id = str(bore.get("route_id") or bore.get("network_id") or "")
        if route_id and (span := _asset_span(bore)) is not None:
            route_name = "当前渠道工程" if route_id == "water_profile" else route_id.removeprefix("pressure_route:")
            group, name = bore_routes.get(route_id, (route_id, bore.get("route_name") or route_name))
            bores_by_group[group].append((span, bore, name))
    result = {}
    connections = defaultdict(list)
    for candidate in inputs.get("transition_candidates", ()):
        route_id = str(candidate.get("route_id") or "water_profile")
        if route_id in displayed_routes and _asset_span(candidate):
            connections[displayed_routes[route_id][0]].append(candidate)
    for group in dict.fromkeys((*networks_by_group, *bores_by_group)):
        entries = networks_by_group.get(group, ())
        stationed = [(span, network, asset) for network, _ in entries for asset in network.get("assets", ())
                     if (span := _asset_span(asset)) is not None]
        direct_bores = bores_by_group.get(group, ())
        extents = [span for span, _, _ in stationed]
        extents.extend(span for span, _, _ in direct_bores)
        extents.extend(_asset_span(candidate) for candidate in connections[group])
        for network, _ in entries:
            declared = network.get("source_route_extent")
            if isinstance(declared, (list, tuple)) and len(declared) == 2:
                extent = _span(*declared)
                if extent is not None:
                    extents.append(extent)
        if not extents:
            continue
        start = min(extent[0] for extent in extents)
        end = max(extent[1] for extent in extents)
        owned = {id(bore) for _, bore, _ in direct_bores}
        bores = tuple(bore for bore in all_bores if id(bore) in owned or any(
            trenchless_intersections([bore], network, start, end) for network, _ in entries))
        alignments = {id(network["alignment"]): network["alignment"]
                      for network, _ in entries if network.get("alignment")}
        for candidate in connections[group]:
            if plan := candidate.get("plan_alignment"):
                alignments[id(plan)] = plan
        for bore in bores:
            if elements := bore.get("plan_elements"):
                alignments[id(elements)] = {"elements": elements, "ip_points": [],
                                            "start_station": elements[0]["station_start"]}
        first, name = entries[0] if entries else ({}, direct_bores[0][2])
        result[group] = ChannelProfileGroup(
            name, first.get("station_prefix") or "K", (start, end),
            tuple((network, asset) for _, network, asset in sorted(stationed, key=lambda entry: entry[0][0])),
            bores, tuple(alignments.values()), tuple(connections[group]),
        )
    return result


class RouteDesignProfilePage(QWidget):
    """Display the adopted longitudinal design and available original ground."""

    source_selected = Signal(object)
    precise_requested = Signal()
    connection_selected = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("channelDesignProfilePage")
        self._group = None
        self._terrain = None
        self._source_ranges = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 9, 9, 6)
        layout.setSpacing(6)
        self.title = QLabel("设计纵断面")
        self.title.setTextFormat(Qt.PlainText)
        self.title.setStyleSheet("font-size:20px;font-weight:600;color:#18212E")
        layout.addWidget(self.title)
        self._preview = ProfilePreviewPane(self)
        self.chart, self.status = self._preview.chart, self._preview.status
        layout.addWidget(self._preview, 1)
        self.source_box = QWidget()
        self.source_layout = QVBoxLayout(self.source_box)
        self.source_layout.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("管段纵断面来源设置"))
        self.source_choice = QComboBox()
        self.source_choice.setAccessibleName("设计纵断面管段")
        bar.addWidget(self.source_choice, 1)
        self.open_source = QPushButton("打开纵断面来源")
        bar.addWidget(self.open_source)
        self.open_source.clicked.connect(lambda: self.source_selected.emit(self.source_choice.currentData()))
        self.source_layout.addLayout(bar)
        self.source_choice.activated.connect(lambda _: self.source_selected.emit(self.source_choice.currentData()))
        self.source_box.hide()
        layout.addWidget(self.source_box)
        self.precise_button = QPushButton("精确剖切与导出…")
        self.precise_button.clicked.connect(self.precise_requested)
        layout.addWidget(self.precise_button, alignment=Qt.AlignRight)
        self.chart.station_clicked.connect(self._open_station)
        self.chart.connection_clicked.connect(self.connection_selected)

    def _open_station(self, station):
        if self._group:
            for candidate in self._group.connections:
                if candidate.get("candidate_id") and candidate["station_start"] <= station <= candidate["station_end"]:
                    self.connection_selected.emit(candidate["candidate_id"])
                    return
        for key, (start, end) in self._source_ranges.items():
            if start <= station <= end:
                self.source_selected.emit(key)
                return

    def set_source_choices(self, choices, ranges, selected):
        self._source_ranges = ranges
        with QSignalBlocker(self.source_choice):
            self.source_choice.clear()
            for key, label in choices.items():
                self.source_choice.addItem(label, key)
                if key == selected:
                    self.source_choice.setCurrentIndex(self.source_choice.count() - 1)
        self.source_box.setVisible(bool(choices))

    def set_context(self, group, *, terrain=None):
        if group is self._group and terrain is self._terrain:
            return
        self._group, self._terrain = group, terrain
        self.chart.set_boundaries(group.boundaries() if group else ())
        intervals = []
        for candidate in group.connections if group else ():
            if not candidate.get("candidate_id"):
                continue
            start, end = _asset_span(candidate)
            state = connection_state_label(candidate)
            ends = " → ".join(str(v or "待补") for v in candidate.get("source_types", ()))
            label = f"{candidate.get('name') or '连接段'} · {state}\n{ends}　长度 {end-start:g} m"
            color = {"默认估算": "#69c9c9", "待设置": "#ef9a43", "不计": "#c6bdad"}.get(state, "#b7c2cb")
            intervals.append((start, end, candidate["candidate_id"], color, label))
        self.chart.set_connections(intervals)
        self.title.setText(f"{group.name} · 设计纵断面" if group else "设计纵断面")
        if self.isVisible():
            self._start()

    def _start(self):
        group = self._group
        if group is None:
            self._preview.clear()
            self.status.setText("暂无可预览的设计纵断面")
            return
        self._preview.prepare(group.read_series, terrain=self._terrain, alignment=group.alignments or None,
                              station_prefix=group.station_prefix, station_bounds=group.station_bounds)
        self._preview.start()

    def showEvent(self, event):
        super().showEvent(event)
        self._start()

    def hideEvent(self, event):
        self._preview.clear()
        super().hideEvent(event)
