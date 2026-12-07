"""在当前地形的真实开挖范围内，以等距横断面估算编辑中的基坑量。"""
from threading import Event

import numpy as np
from PySide6.QtCore import QObject, QRunnable, Signal

from 土石方计算.core.tin_interpolator import TINInterpolator
from 土石方计算.services.aqueduct_frames import _alignment, _frame_source_asset
from 土石方计算.services.aqueduct_substructure_pits import substructure_pits
from 土石方计算.services.layered_excavation import split_excavation_layers
from 土石方计算.services.pit_sections import pit_route, pit_slice


def estimate_pits(owner, tin, alignment, cancelled):
    if cancelled():
        return {}
    asset = _frame_source_asset(owner)
    route = _alignment(asset, alignment)
    interp = TINInterpolator(tin)
    zmin, zmax = float(tin.points[:,2].min()), float(tin.points[:,2].max())
    values = {row["pier_id"]:dict(cut=0., fill=0., soil=0., rock=0., reach=0.)
              for row in asset["section"]["aqueduct_frame_layout"]["generated_snapshot"]["piers"]}
    def pits():
        for row in asset["section"]["aqueduct_frame_layout"]["generated_snapshot"]["piers"]:
            if cancelled():
                return
            try:
                yield from substructure_pits(asset,route,route_id="preview",parent_asset_id=asset["asset_id"],
                                             tin=tin,cancelled=cancelled,pier_records=[row],interpolator=interp)
            except (ValueError, TypeError, KeyError) as exc:
                values[row["pier_id"]]["error"] = str(exc)
    for pit in pits():
        if cancelled():
            return {}
        result = values[pit["substructure_pier_id"]]
        try:
            element,cfg,lo = pit_route(pit,tin)
            length = element["length"]
            pit.update(station_start=0.,station_end=length,pit_local_start=lo,
                       surveyed_opening=cfg["surveyed_opening"])
            centre = np.asarray(cfg["center"])
            direction = np.asarray(cfg["direction"])
            result["reach"] = max(result["reach"],abs(lo),abs(lo+length))
            # Separate permanent-member boundaries to avoid smearing their occupancy.
            boundaries = {0.,length, *np.linspace(0.,length,13)}
            for member in pit["associated_pier_occupancy"]:
                for key in ("local_start","local_end"):
                    value = member[key]-lo
                    if 0 < value < length:
                        boundaries.add(value)
            limits = sorted(boundaries)
            for a,b in zip(limits,limits[1:]):
                if cancelled():
                    return {}
                station = (a+b)/2
                section = pit_slice(pit,station,centre+(station+lo)*direction,direction,interp,
                                    terrain_min=zmin,terrain_max=zmax)
                cut = section["gross"]["excavation"]
                layers = split_excavation_layers(cut,section["ground"],pit["construction"])
                for key,area in (("cut",cut.area),("fill",section["gross"]["backfill"].area),
                                 ("soil",layers["overburden"].area),("rock",layers["bedrock"].area)):
                    result[key] += area*(b-a)
        except (ValueError,TypeError,KeyError) as error:
            result["error"] = str(error)
    return values


class _EstimateSignals(QObject):
    ready = Signal(int,object,str)


class PitEstimateJob(QRunnable):
    def __init__(self, revision, asset, tin, alignment):
        super().__init__()
        self.revision, self.inputs = revision,(asset,tin,alignment)
        self.cancel = Event()
        self.signals = _EstimateSignals()

    def run(self):
        try:
            values = estimate_pits(*self.inputs,self.cancel.is_set)
            error = ""
        except Exception as exc:
            values, error = {},str(exc)
        if not self.cancel.is_set():
            self.signals.ready.emit(self.revision,values,error)
