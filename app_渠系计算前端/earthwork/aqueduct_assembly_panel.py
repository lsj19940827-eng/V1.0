"""Read-only lower-structure drawings in the section workbench."""
from collections import defaultdict

from PySide6.QtCore import Qt, Signal, QThreadPool
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QPushButton, QTabBar, QVBoxLayout, QWidget

from .aqueduct_substructure_view import AqueductSubstructureView
from .theme import set_role


def _legacy_rows(section, snapshot):
    by_station = defaultdict(list)
    members = {item.get("component_id"): item for item in section.get("discrete_components", ())}
    for column in snapshot.get("columns", ()):
        by_station[column["station"]].append(column)
    rows = []
    for station, columns in sorted(by_station.items()):
        shapes = []
        for col in columns:
            for key, kind in (("component_id", "column"), ("foundation_component_id", "footing")):
                member = members.get(col.get(key))
                if not member:
                    continue
                x0, x1 = member["station_start"] - station, member["station_end"] - station
                lo, hi = member["bottom_elevation"], member["top_elevation"]
                shapes.append(dict(kind=kind, closed=True, points=[[x0, lo], [x1, lo], [x1, hi], [x0, hi]]))
        first = columns[0]
        label = f"{len(rows) + 1}#"
        rows.append(dict(station=station, pier_id=label, label=label, preset_id="legacy",
                         preset={"name": "排架柱与扩大基础"}, contours={"side": shapes},
                         frame_top_elevation=first["top_elevation"], invert_elevation=first["inner_invert_elevation"],
                         ground_elevation=first["terrain_elevation"],
                         foundation_bottom_elevation=min(c.get("foundation_bottom_elevation", c["bottom_elevation"])
                                                         for c in columns)))
    return rows


class AqueductAssemblyPanel(QWidget):
    selected = Signal(int)
    configure_requested = Signal()
    edit_requested = Signal(int)
    pit_summary_changed = Signal(str)

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        from PySide6.QtWidgets import QLabel
        self.completion = QLabel()
        self.completion.setWordWrap(True)
        layout.addWidget(self.completion)
        bar = QHBoxLayout()
        self.modes = set_role(QTabBar(), "segmented")
        for name in ("全线纵剖总装图", "单墩三视图", "基坑横顺剖面"):
            self.modes.addTab(name)
        bar.addWidget(self.modes)
        bar.addStretch()
        self.choice = QComboBox()
        self.choice.setAccessibleName("选中墩")
        bar.addWidget(self.choice)
        layout.addLayout(bar)
        self.drawing = AqueductSubstructureView()
        self.drawing.setProperty("readOnly", True)
        layout.addWidget(self.drawing, 1)
        self.configure_button = QPushButton("立即配置排架与基础")
        self.configure_button.clicked.connect(self.configure_requested)
        layout.addWidget(self.configure_button, 0, Qt.AlignHCenter)
        self.rows = []
        self._volumes = {}
        self._summary = ""
        self._asset = self._terrain = self._alignment = None
        self._pit_job = None
        self._pit_key = None
        self._revision = 0
        self.modes.currentChanged.connect(self._change_mode)
        self.choice.currentIndexChanged.connect(self._select)
        self.drawing.pierRequested.connect(self.choice.setCurrentIndex)
        self.drawing.pierActivated.connect(self.edit_requested)

    def select_nearest(self, station):
        offset = float(self._asset.get("station_offset", 0.))
        index = min(range(len(self.rows)), key=lambda i: abs(self.rows[i]["station"] + offset - station), default=-1)
        self.choice.setCurrentIndex(index)

    def set_asset(self, asset, terrain, alignment, station, format_station, *, route_id=None):
        previous_route = getattr(self, "_route_id", None)
        self._route_id = route_id
        previous_station = getattr(self, "_station", None)
        self._station = station
        if self._asset is asset and self._terrain is terrain and self._alignment is alignment and previous_route == route_id:
            if station != previous_station:
                self.select_nearest(station)
            return
        selected_id = None
        if self._asset and self._asset.get("asset_id") == asset.get("asset_id") and previous_route == route_id and previous_station == station:
            index = self.choice.currentIndex()
            if 0 <= index < len(self.rows):
                selected_id = self.rows[index]["pier_id"]
        self._asset, self._terrain, self._alignment = asset, terrain, alignment
        self._volumes = {}
        self._summary = ""
        section = asset.get("section") or {}
        layout = section.get("aqueduct_frame_layout") or {}
        snapshot = layout.get("generated_snapshot") or {}
        from .aqueduct_scope import aqueduct_overview, waterstop_status
        body, lower, _ = aqueduct_overview(asset, alignment=alignment)
        legacy = " · 编辑时升级旧排架" if layout and layout.get("schema_version") != 2 else ""
        self.completion.setText(f"① 上部槽身 · {body}　② 下部排架与基坑 · {lower}{legacy}　③ 附属与范围 · {waterstop_status(asset)}")
        modern = bool(snapshot.get("piers"))
        self.rows = snapshot.get("piers") or _legacy_rows(section, snapshot)
        self.drawing.set_site(asset, terrain, alignment)
        self.choice.blockSignals(True)
        self.choice.clear()
        offset = float(asset.get("station_offset", 0.))
        for row in self.rows:
            self.choice.addItem(f"{row['label']}  {format_station(row['station'] + offset)}")
        selected = next((i for i,row in enumerate(self.rows) if row["pier_id"] == selected_id), None)
        if selected is None:
            self.select_nearest(station)
        else:
            self.choice.setCurrentIndex(selected)
        self.configure_button.hide()
        self.choice.blockSignals(False)
        self.choice.setVisible(bool(self.rows))
        self.modes.setTabEnabled(1, modern)
        self.modes.setTabEnabled(2, modern)
        for index in (1, 2):
            self.modes.setTabVisible(index, modern)
        if not modern:
            self.modes.setCurrentIndex(0)
        self._change_mode(self.modes.currentIndex())
        self._select(self.choice.currentIndex())

    def _change_mode(self, index):
        self.drawing.set_mode(("profile", "pier", "pit")[index])

    def _select(self, index):
        self.drawing.set_piers(self.rows, index)
        self.selected.emit(index)
        self._show_totals()

    def _show_totals(self):
        index = self.choice.currentIndex()
        selected = self._volumes.get(self.rows[index]["pier_id"]) if 0 <= index < len(self.rows) else None
        detail = ""
        if selected:
            detail = (f"{self.rows[index]['label']} · "+selected["error"] if selected.get("error") else
                      f"{self.rows[index]['label']} · 土方 {selected['soil']:,.3f} m³ · 石方 {selected['rock']:,.3f} m³ · 回填 {selected['fill']:,.3f} m³")
        self.pit_summary_changed.emit("\n".join(filter(None,(self._summary, detail))))

    def cancel_estimate(self):
        self._revision += 1
        if self._pit_job is not None:
            self._pit_job.cancel.set()
            self._pit_job = None
            self._pit_key = None

    def show_pit_quantities(self, result, route_id):
        key = (id(self._asset), id(self._terrain), id(self._alignment), id(result), route_id)
        if key == self._pit_key:
            return
        self.cancel_estimate()
        self._pit_key = key
        modern = (self._asset.get("section", {}).get("aqueduct_frame_layout") or {}).get("schema_version") == 2
        if not modern or not self.rows:
            self.pit_summary_changed.emit("")
            return
        owners = {row["asset_id"] for row in (result or {}).get("rows", ()) if row.get("route_id") == route_id
                  and row.get("original_asset_id", row["asset_id"]) == self._asset["asset_id"]}
        piers = [p for p in (result or {}).get("aqueduct_substructure_piers", ()) if p["asset_id"] in owners and p.get("route_id",route_id) == route_id]
        if piers:
            self._volumes = {p["pier_id"]: {key:(p.get("pit_quantities") or {}).get(field,0.) for key, field in
                             (("soil","overburden_volume"),("rock","bedrock_volume"),("fill","backfill_volume"))} for p in piers}
            cut, fill = (sum((p.get("pit_quantities") or {}).get(k, 0.) for p in piers)
                         for k in ("excavation_volume", "backfill_volume"))
            self._summary = f"已计基坑开挖 {cut:,.3f} m³ · 回填 {fill:,.3f} m³"
            self._show_totals()
        elif self._terrain is not None:
            from .aqueduct_pit_preview import PitEstimateJob
            self._summary = "正在按当前地形预估基坑挖填…"
            self._show_totals()
            self._pit_job = PitEstimateJob(self._revision, self._asset, self._terrain, self._alignment)
            self._pit_job.signals.ready.connect(self._estimate_ready)
            QThreadPool.globalInstance().start(self._pit_job)
        else:
            self._summary = "导入地形后预估基坑挖填"
            self._show_totals()

    def _estimate_ready(self, revision, values, error):
        if revision != self._revision:
            return
        self._pit_job = None
        self._volumes = values
        valid = [v for v in values.values() if not v.get("error")]
        if error:
            self._summary = "基坑挖填待核 · " + error
        else:
            cut, fill = (sum(v[k] for v in valid) for k in ("cut", "fill"))
            self._summary = f"预计基坑开挖 {cut:,.3f} m³ · 回填 {fill:,.3f} m³"
            if len(valid) < len(values):
                labels = [r["label"] for r in self.rows if values.get(r["pier_id"],{}).get("error")]
                self._summary += " · 待复核：" + "、".join(labels)
        self._show_totals()
