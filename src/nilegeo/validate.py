"""Row-level validation. Bad rows are quarantined or repaired, never silently dropped."""
from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass, field

from shapely import make_valid
from shapely.geometry import box, shape
from shapely.geometry.base import BaseGeometry

from .config import GEOM_TYPES, Layer


@dataclass
class Report:
    layer: str
    read: int = 0
    kept: int = 0
    outside_region: int = 0
    repaired_geometry: int = 0
    rejected: Counter = field(default_factory=Counter)
    warnings: Counter = field(default_factory=Counter)

    def to_dict(self) -> dict:
        return {
            "layer": self.layer,
            "features_read": self.read,
            "features_kept": self.kept,
            "outside_region": self.outside_region,
            "geometries_repaired": self.repaired_geometry,
            "rejected": dict(self.rejected),
            "warnings": dict(self.warnings),
        }


def _in_wgs84(g: BaseGeometry) -> bool:
    minx, miny, maxx, maxy = g.bounds
    return -180 <= minx <= maxx <= 180 and -90 <= miny <= maxy <= 90


def validate_features(layer: Layer, features: list[dict], region: tuple[float, float, float, float]):
    """Return (rows, report). Each row is (id, properties, geometry)."""
    rep = Report(layer.id)
    region_poly = box(*region)
    rows, seen = [], set()
    for i, feat in enumerate(features):
        rep.read += 1
        props = feat.get("properties") or {}
        geom_json = feat.get("geometry")
        if not geom_json:
            rep.rejected["missing_geometry"] += 1
            continue
        try:
            g = shape(geom_json)
        except Exception:
            rep.rejected["unparseable_geometry"] += 1
            continue
        if g.is_empty:
            rep.rejected["empty_geometry"] += 1
            continue
        if g.geom_type not in GEOM_TYPES[layer.geometry_family]:
            rep.rejected["wrong_geometry_type"] += 1
            continue
        if not _in_wgs84(g):
            rep.rejected["coordinates_out_of_range"] += 1
            continue
        if not g.is_valid:
            g = make_valid(g)
            if g.is_empty or g.geom_type not in GEOM_TYPES[layer.geometry_family] | {"GeometryCollection"}:
                rep.rejected["unrepairable_geometry"] += 1
                continue
            if g.geom_type == "GeometryCollection":
                parts = [p for p in g.geoms if p.geom_type in GEOM_TYPES[layer.geometry_family]]
                if not parts:
                    rep.rejected["unrepairable_geometry"] += 1
                    continue
                from shapely import union_all
                g = union_all(parts)
            rep.repaired_geometry += 1
        if not g.intersects(region_poly):
            rep.outside_region += 1
            continue
        missing = [k for k in layer.required if props.get(k) in (None, "")]
        if missing:
            rep.rejected["missing_required_field"] += 1
            continue
        if layer.id_field:
            fid = props.get(layer.id_field)
        else:  # no source id: stable content hash, independent of row order
            fid = hashlib.sha1((str(props.get("name")) + g.wkb_hex).encode()).hexdigest()[:12]
        if fid is None:
            rep.rejected["missing_id"] += 1
            continue
        fid = str(fid)
        if fid in seen:
            rep.rejected["duplicate_id"] += 1
            continue
        seen.add(fid)
        rows.append((fid, {k: props.get(k) for k in layer.keep}, g))
        rep.kept += 1
    return rows, rep
