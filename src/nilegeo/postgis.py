"""Load the GeoParquet layers into PostGIS (idempotent, one transaction)."""
from __future__ import annotations

import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from .config import LAYER_BY_ID

SQL_TYPES = {pa.types.is_string: "text", pa.types.is_int64: "bigint", pa.types.is_floating: "double precision",
             pa.types.is_boolean: "boolean"}


def _sql_type(t: pa.DataType) -> str:
    for test, name in SQL_TYPES.items():
        if test(t):
            return name
    raise TypeError(f"unsupported column type {t}")


def load(root: Path, dsn: str, schema: str = "nilegeo") -> dict:
    import psycopg
    manifest = json.loads((Path(root) / "manifest.json").read_text())
    counts = {}
    with psycopg.connect(dsn) as con:
        con.execute("CREATE EXTENSION IF NOT EXISTS postgis")
        con.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        con.execute(f"CREATE SCHEMA {schema}")
        for lid, info in manifest["layers"].items():
            table = pq.read_table(Path(root) / info["path"])
            props = list(LAYER_BY_ID[lid].keep)
            cols = ", ".join(f"{c} {_sql_type(table.schema.field(c).type)}" for c in props)
            con.execute(f"CREATE TABLE {schema}.{lid} (id text PRIMARY KEY, {cols}, geom geometry(Geometry, 4326) NOT NULL)")
            names = ["id"] + props
            with con.cursor() as cur, cur.copy(
                    f"COPY {schema}.{lid} ({', '.join(names)}, geom) FROM STDIN") as cp:
                data = {c: table.column(c).to_pylist() for c in names}
                wkb = table.column("geometry").to_pylist()
                for i in range(table.num_rows):
                    # hex EWKB with SRID 4326 (type flag 0x20000000), little-endian WKB from shapely
                    cp.write_row([data[c][i] for c in names] + [_ewkb_hex(wkb[i])])
            con.execute(f"CREATE INDEX {lid}_geom_gix ON {schema}.{lid} USING GIST (geom)")
            n = con.execute(f"SELECT count(*) FROM {schema}.{lid}").fetchone()[0]
            if n != info["rows"]:
                raise RuntimeError(f"{lid}: loaded {n} rows, manifest says {info['rows']}")
            counts[lid] = n
        con.execute(f"CREATE TABLE {schema}.meta (dataset_version text NOT NULL, loaded_at timestamptz NOT NULL DEFAULT now())")
        con.execute(f"INSERT INTO {schema}.meta (dataset_version) VALUES (%s)", [manifest["version"]])
        con.execute("ANALYZE")
    return {"dataset_version": manifest["version"], "rows": counts}


def _ewkb_hex(wkb: bytes) -> str:
    import struct
    order = wkb[0]
    fmt = "<I" if order == 1 else ">I"
    (gtype,) = struct.unpack(fmt, wkb[1:5])
    if gtype & 0x20000000:
        return wkb.hex()
    return (wkb[:1] + struct.pack(fmt, gtype | 0x20000000) + struct.pack(fmt, 4326) + wkb[5:]).hex()
