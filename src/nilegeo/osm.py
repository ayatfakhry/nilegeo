"""OpenStreetMap layers: Overpass snapshots stored in the repository, converted to GeoJSON-like features.

OSM changes daily, so these layers are snapshots, not pinned downloads. The snapshot file, its checksum and the
OSM database timestamp are recorded; builds read the stored snapshot. `nilegeo build --refresh-osm` takes a new one.
"""
from __future__ import annotations

import json
from pathlib import Path

import httpx

from .config import Layer
from .ingest import ChecksumMismatch, load_lock, sha256_file

OVERPASS_URL = "https://overpass-api.de/api/interpreter"
USER_AGENT = "nilegeo/0.1 (open-source geodata pipeline)"


def overpass_query(layer: Layer) -> str:
    return ('[out:json][timeout:300];area["ISO3166-1"="EG"][admin_level=2]->.a;'
            f"({layer.overpass}(area.a););out center tags;")


def fetch_osm_snapshot(layer: Layer, snap_dir: Path, lock_path: Path, refresh: bool = False,
                       client: httpx.Client | None = None) -> Path:
    snap_dir.mkdir(parents=True, exist_ok=True)
    dest = snap_dir / layer.snapshot_file
    if refresh or not dest.exists():
        own = client is None
        client = client or httpx.Client(timeout=330, headers={"User-Agent": USER_AGENT})
        try:
            r = client.post(OVERPASS_URL, data={"data": overpass_query(layer)})
            r.raise_for_status()
            data = r.json()  # fails loudly on a truncated or HTML error response
            if "elements" not in data:
                raise RuntimeError(f"{layer.id}: Overpass response has no elements")
            dest.write_bytes(r.content)
        finally:
            if own:
                client.close()
    raw = json.loads(dest.read_text())
    digest = sha256_file(dest)
    lock = load_lock(lock_path)
    entry = lock.get(layer.id)
    new = {"source": "overpass", "query": overpass_query(layer), "sha256": digest, "bytes": dest.stat().st_size,
           "osm_base": raw.get("osm3s", {}).get("timestamp_osm_base"), "license": "ODbL-1.0"}
    if entry is None or refresh:
        lock[layer.id] = new
        lock_path.write_text(json.dumps(lock, indent=2, sort_keys=True) + "\n")
    elif entry["sha256"] != digest:
        raise ChecksumMismatch(f"{layer.id}: snapshot differs from lock file")
    return dest


def to_features(layer: Layer, raw: dict) -> tuple[list[dict], dict]:
    """Overpass elements -> point features. Returns (features, notes)."""
    feats, notes = [], {"name_from_other_tag": 0, "geometry_from_way_or_relation_center": 0}
    for el in raw["elements"]:
        tags = el.get("tags") or {}
        if "lat" in el and "lon" in el:
            lon, lat = el["lon"], el["lat"]
        elif "center" in el:
            lon, lat = el["center"]["lon"], el["center"]["lat"]
            notes["geometry_from_way_or_relation_center"] += 1
        else:
            lon = lat = None
        name = tags.get("name")
        if not name:
            alt = tags.get("name:en") or tags.get("name:ar")
            if alt:
                name = alt
                notes["name_from_other_tag"] += 1
        props = {k: tags.get(v) for k, v in
                 (("name", None), ("name_en", "name:en"), ("name_ar", "name:ar"), ("operator", "operator"),
                  ("healthcare", "healthcare"), ("emergency", "emergency"), ("station", "station")) if v}
        props["name"] = name
        props["osm_type"] = el["type"]
        props["osm_ref"] = f"{el['type']}/{el['id']}"
        feats.append({"type": "Feature", "properties": props,
                      "geometry": None if lon is None else {"type": "Point", "coordinates": [lon, lat]}})
    return feats, {k: v for k, v in notes.items() if v}
