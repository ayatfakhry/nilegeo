"""End-to-end pipeline: fetch -> validate -> GeoParquet -> STAC -> manifest."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import pyarrow.parquet as pq

from . import stac
from .config import LAYERS, LAYER_BY_ID, REGION_BBOX, REGION_NAME, paths
from .geoparquet import write_geoparquet
from .ingest import content_sha256, fetch_layer, sha256_file
from .osm import fetch_osm_snapshot, to_features
from .validate import validate_features


def load_features(path: Path) -> list[dict]:
    return json.loads(path.read_text())["features"]


def build_layer(layer, features: list[dict], parquet_dir: Path, region=REGION_BBOX):
    rows, rep = validate_features(layer, features, region)
    if not rows:
        raise RuntimeError(f"{layer.id}: no valid features after validation")
    dest = parquet_dir / f"{layer.id}.parquet"
    info = write_geoparquet(rows, layer.keep, dest)
    info.update(sha256=sha256_file(dest), content_sha256=content_sha256(dest), bytes=dest.stat().st_size, path=f"parquet/{layer.id}.parquet")
    return info, rep


def _columns(path: Path) -> list[dict]:
    out = []
    for f in pq.read_schema(path):
        if f.name == "bbox":
            continue
        out.append({"name": f.name, "type": str(f.type)})
    return out


def build_one(layer, root: Path, source_dir: Path | None = None, refresh_osm: bool = False):
    """Fetch, validate and write one layer. Returns (manifest_entry, report_dict, columns)."""
    p = paths(root)
    p["parquet"].mkdir(parents=True, exist_ok=True)
    notes = {}
    if layer.source == "osm":
        src = (source_dir / layer.snapshot_file) if source_dir else fetch_osm_snapshot(layer, p["snapshots"], p["lock"], refresh_osm)
        feats, notes = to_features(layer, json.loads(src.read_text()))
    else:
        src = (source_dir / layer.source_file) if source_dir else fetch_layer(layer, p["raw"], p["lock"])
        feats = load_features(src)
    info, rep = build_layer(layer, feats, p["parquet"])
    rep.warnings.update(notes)
    info["source"] = {"name": layer.provider, "license": layer.license}
    return info, rep.to_dict(), _columns(p["parquet"] / f"{layer.id}.parquet")


def finalize(root: Path, infos: dict, reports: list[dict], columns: dict, created: str | None = None) -> dict:
    """Write the quality report, STAC catalog and manifest for the layers built so far."""
    p = paths(root)
    for k in ("stac", "reports"):
        p[k].mkdir(parents=True, exist_ok=True)
    order = {l.id: i for i, l in enumerate(LAYERS)}
    infos = dict(sorted(infos.items(), key=lambda kv: order[kv[0]]))
    h = hashlib.sha256()
    for lid in sorted(infos):
        h.update(infos[lid]["content_sha256"].encode())
    manifest = {
        "region": REGION_NAME, "region_bbox": list(REGION_BBOX),
        "version": h.hexdigest()[:12],
        "created": created or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "layers": infos,
    }
    reports = sorted(reports, key=lambda r: order[r["layer"]])
    (p["reports"] / "quality.json").write_text(json.dumps({"dataset_version": manifest["version"], "layers": reports}, indent=2) + "\n")
    stac.build_catalog(p["stac"], manifest, {k: columns[k] for k in infos})
    p["manifest"].write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def run(root: Path, layer_ids: list[str] | None = None, source_dir: Path | None = None, created: str | None = None,
        refresh_osm: bool = False) -> dict:
    """Run the pipeline. source_dir overrides downloads (used by tests and offline reruns).
    OSM layers read the stored snapshot in <root>/snapshots unless refresh_osm is set."""
    layers = [LAYER_BY_ID[i] for i in layer_ids] if layer_ids else list(LAYERS)
    infos, reports, columns = {}, [], {}
    for layer in layers:
        infos[layer.id], rep, columns[layer.id] = build_one(layer, root, source_dir, refresh_osm)
        reports.append(rep)
    return finalize(root, infos, reports, columns, created)
