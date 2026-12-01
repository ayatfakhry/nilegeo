"""Storage backends for the API. Both return identical GeoJSON features for the same query.

DuckBackend reads the GeoParquet files directly. PostgisBackend reads tables created by `nilegeo load-postgis`.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path

import duckdb
import shapely
from shapely.geometry import box, mapping, shape

from .config import LAYER_BY_ID


def haversine_km(lon1, lat1, lon2, lat2) -> float:
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _clean(v):
    return None if isinstance(v, float) and math.isnan(v) else v


class DuckBackend:
    name = "geoparquet+duckdb"

    def __init__(self, root: Path, manifest: dict):
        self.root, self.manifest = Path(root), manifest
        self.con = duckdb.connect()

    def _src(self, layer: str) -> str:
        p = str((self.root / self.manifest["layers"][layer]["path"]).resolve()).replace("'", "''")
        return f"read_parquet('{p}')"

    def _run(self, sql, params):
        return self.con.cursor().execute(sql, params).fetchall()

    @staticmethod
    def _feature(row, props):
        fid, *vals, wkb = row
        return {"type": "Feature", "id": fid, "properties": {k: _clean(v) for k, v in zip(props, vals)},
                "geometry": mapping(shapely.from_wkb(bytes(wkb)))}

    def items(self, layer, bbox, q, filters, limit, offset):
        props = list(LAYER_BY_ID[layer].keep)
        where, params = [], []
        for k, v in filters.items():
            where.append(f"{k} = ?")
            params.append(v)
        if q:
            where.append("lower(name) LIKE ?")
            params.append(f"%{q.lower()}%")
        if bbox:
            where.append("bbox.xmin <= ? AND bbox.xmax >= ? AND bbox.ymin <= ? AND bbox.ymax >= ?")
            params += [bbox[2], bbox[0], bbox[3], bbox[1]]
        w = (" WHERE " + " AND ".join(where)) if where else ""
        rows = self._run(f"SELECT {', '.join(['id'] + props + ['geometry'])} FROM {self._src(layer)}{w} ORDER BY id", params)
        feats = [self._feature(r, props) for r in rows]
        if bbox:
            region = box(*bbox)
            feats = [f for f in feats if shape(f["geometry"]).intersects(region)]
        return len(feats), feats[offset:offset + limit]

    def item(self, layer, fid):
        props = list(LAYER_BY_ID[layer].keep)
        rows = self._run(f"SELECT {', '.join(['id'] + props + ['geometry'])} FROM {self._src(layer)} WHERE id = ?", [fid])
        return self._feature(rows[0], props) if rows else None

    def near(self, layer, lon, lat, radius_km, limit):
        props = list(LAYER_BY_ID[layer].keep)
        dlat = radius_km / 111.0
        dlon = radius_km / (111.0 * max(math.cos(math.radians(lat)), 0.01))
        rows = self._run(
            f"SELECT {', '.join(['id'] + props + ['geometry'])} FROM {self._src(layer)} "
            "WHERE bbox.xmin BETWEEN ? AND ? AND bbox.ymin BETWEEN ? AND ?",
            [lon - dlon, lon + dlon, lat - dlat, lat + dlat])
        out = []
        for r in rows:
            f = self._feature(r, props)
            x, y = f["geometry"]["coordinates"][:2]
            d = haversine_km(lon, lat, x, y)
            if d <= radius_km:
                f["properties"]["distance_km"] = round(d, 3)
                out.append(f)
        out.sort(key=lambda f: (f["properties"]["distance_km"], f["id"]))
        return out[:limit]


class PostgisBackend:
    name = "postgis"

    def __init__(self, dsn: str, manifest: dict, schema: str = "nilegeo"):
        import psycopg
        self._psycopg = psycopg
        self.dsn, self.manifest, self.schema = dsn, manifest, schema
        from psycopg_pool import ConnectionPool
        self.pool = ConnectionPool(dsn, min_size=1, max_size=int(os.environ.get("NILEGEO_POOL_MAX", "8")), open=True)
        with self.pool.connection() as con:
            row = con.execute(f"SELECT dataset_version FROM {schema}.meta").fetchone()
        if not row or row[0] != manifest["version"]:
            raise RuntimeError(f"PostGIS holds dataset {row[0] if row else None}, expected {manifest['version']}; run `nilegeo load-postgis`")

    def _rows(self, sql, params):
        with self.pool.connection() as con:
            return con.execute(sql, params).fetchall()

    def _feature(self, row, props):
        fid, *vals, gj = row
        return {"type": "Feature", "id": fid, "properties": dict(zip(props, vals)), "geometry": json.loads(gj)}

    def _select(self, layer):
        props = list(LAYER_BY_ID[layer].keep)
        cols = ", ".join(["id"] + props + ["ST_AsGeoJSON(geom, 15)"])
        return props, f"SELECT {cols} FROM {self.schema}.{layer}"

    def items(self, layer, bbox, q, filters, limit, offset):
        props, base = self._select(layer)
        where, params = [], []
        for k, v in filters.items():
            where.append(f"{k} = %s")
            params.append(v)
        if q:
            where.append("lower(name) LIKE %s")
            params.append(f"%{q.lower()}%")
        if bbox:
            where.append("ST_Intersects(geom, ST_MakeEnvelope(%s, %s, %s, %s, 4326))")
            params += list(bbox)
        w = (" WHERE " + " AND ".join(where)) if where else ""
        total = self._rows(f"SELECT count(*) FROM {self.schema}.{layer}{w}", params)[0][0]
        rows = self._rows(f"{base}{w} ORDER BY id LIMIT %s OFFSET %s", params + [limit, offset])
        return total, [self._feature(r, props) for r in rows]

    def item(self, layer, fid):
        props, base = self._select(layer)
        rows = self._rows(f"{base} WHERE id = %s", [fid])
        return self._feature(rows[0], props) if rows else None

    def near(self, layer, lon, lat, radius_km, limit):
        props, base = self._select(layer)
        dlat = radius_km / 111.0
        dlon = radius_km / (111.0 * max(math.cos(math.radians(lat)), 0.01))
        pt = "ST_SetSRID(ST_MakePoint(%s, %s), 4326)"
        sql = (f"SELECT {', '.join(['id'] + props)}, ST_AsGeoJSON(geom, 15), ST_DistanceSphere(geom, {pt}) / 1000.0 AS d "
               f"FROM {self.schema}.{layer} "
               "WHERE geom && ST_MakeEnvelope(%s, %s, %s, %s, 4326) "
               f"AND ST_DistanceSphere(geom, {pt}) <= %s ORDER BY d, id LIMIT %s")
        rows = self._rows(sql, [lon, lat, lon - dlon, lat - dlat, lon + dlon, lat + dlat, lon, lat, radius_km * 1000.0, limit])
        out = []
        for r in rows:
            f = self._feature(r[:-1], props)
            f["properties"]["distance_km"] = round(r[-1], 3)
            out.append(f)
        return out
