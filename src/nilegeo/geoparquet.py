"""Write and read GeoParquet 1.1 (WKB geometry, bbox covering column, geo metadata)."""
from __future__ import annotations

import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import shapely
from shapely.geometry.base import BaseGeometry

GEOPARQUET_VERSION = "1.1.0"


def _coerce(values: list):
    non_null = [v for v in values if v is not None]
    if not non_null:
        return pa.array(values, type=pa.string())
    if all(isinstance(v, bool) for v in non_null):
        return pa.array(values, type=pa.bool_())
    if all(isinstance(v, int) and not isinstance(v, bool) for v in non_null):
        return pa.array(values, type=pa.int64())
    if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in non_null):
        return pa.array(values, type=pa.float64())
    return pa.array([None if v is None else str(v) for v in values], type=pa.string())


def write_geoparquet(rows: list[tuple[str, dict, BaseGeometry]], columns: tuple[str, ...], dest: Path) -> dict:
    """rows: (id, properties, geometry). Sorted by Hilbert-like order of centroid for spatial locality."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    geoms = [r[2] for r in rows]
    order = _spatial_order(geoms)
    rows = [rows[i] for i in order]
    geoms = [r[2] for r in rows]
    bounds = shapely.bounds(geoms)  # (n,4)
    data = {"id": pa.array([r[0] for r in rows], type=pa.string())}
    for c in columns:
        data[c] = _coerce([r[1].get(c) for r in rows])
    data["bbox"] = pa.StructArray.from_arrays(
        [pa.array(bounds[:, i], type=pa.float64()) for i in range(4)], names=["xmin", "ymin", "xmax", "ymax"])
    data["geometry"] = pa.array(shapely.to_wkb(geoms), type=pa.binary())
    table = pa.table(data)
    total = [float(bounds[:, 0].min()), float(bounds[:, 1].min()), float(bounds[:, 2].max()), float(bounds[:, 3].max())]
    geo = {
        "version": GEOPARQUET_VERSION,
        "primary_column": "geometry",
        "columns": {
            "geometry": {
                "encoding": "WKB",
                "geometry_types": sorted({g.geom_type for g in geoms}),
                "bbox": total,
                "covering": {"bbox": {k: ["bbox", k] for k in ("xmin", "ymin", "xmax", "ymax")}},
            }
        },
    }
    meta = dict(table.schema.metadata or {})
    meta[b"geo"] = json.dumps(geo).encode()
    table = table.replace_schema_metadata(meta)
    pq.write_table(table, dest, compression="zstd", row_group_size=50_000, write_statistics=True)
    return {"rows": len(rows), "bbox": total, "geometry_types": geo["columns"]["geometry"]["geometry_types"]}


def _spatial_order(geoms: list[BaseGeometry]) -> list[int]:
    if not geoms:
        return []
    c = shapely.centroid(geoms)
    xs, ys = shapely.get_x(c), shapely.get_y(c)
    # Morton (Z-order) key on a 16-bit grid.
    def spread(v):
        v = (v | (v << 8)) & 0x00FF00FF
        v = (v | (v << 4)) & 0x0F0F0F0F
        v = (v | (v << 2)) & 0x33333333
        v = (v | (v << 1)) & 0x55555555
        return v
    x0, x1, y0, y1 = xs.min(), xs.max(), ys.min(), ys.max()
    qx = ((xs - x0) / ((x1 - x0) or 1) * 65535).astype("int64")
    qy = ((ys - y0) / ((y1 - y0) or 1) * 65535).astype("int64")
    key = spread(qx) | (spread(qy) << 1)
    return sorted(range(len(geoms)), key=lambda i: (int(key[i]), str(i)))


def read_geo_metadata(path: Path) -> dict:
    meta = pq.read_schema(path).metadata or {}
    return json.loads(meta[b"geo"])
