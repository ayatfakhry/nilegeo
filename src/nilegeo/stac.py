"""Static STAC 1.1 catalog for the GeoParquet layers."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .config import LAYER_BY_ID, REGION_NAME

STAC_VERSION = "1.1.0"
EXT_PROJ = "https://stac-extensions.github.io/projection/v2.0.0/schema.json"
EXT_FILE = "https://stac-extensions.github.io/file/v2.1.0/schema.json"
EXT_TABLE = "https://stac-extensions.github.io/table/v1.2.0/schema.json"
LICENSE = "CC0-1.0"
PARQUET_TYPE = "application/vnd.apache.parquet"


def _write(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, sort_keys=False) + "\n")


def _polygon(b: list[float]) -> dict:
    x0, y0, x1, y1 = b
    return {"type": "Polygon", "coordinates": [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]]}


def build_catalog(stac_dir: Path, manifest: dict, columns: dict[str, list[dict]]) -> list[Path]:
    """manifest: {"version","created","layers":{id:{rows,bbox,sha256,content_sha256,bytes,path}}}.
    Asset hrefs are relative to the catalog so the folder can be hosted anywhere."""
    written = []
    created = manifest["created"]
    version = manifest["version"]
    cat = {
        "type": "Catalog", "stac_version": STAC_VERSION, "id": "nilegeo",
        "title": f"{REGION_NAME} open geodata", "description": f"Validated, versioned vector layers for the {REGION_NAME}.",
        "links": [{"rel": "root", "href": "./catalog.json", "type": "application/json"},
                  {"rel": "self", "href": "./catalog.json", "type": "application/json"}],
    }
    for lid in manifest["layers"]:
        cat["links"].append({"rel": "child", "href": f"./{lid}/collection.json", "type": "application/json", "title": LAYER_BY_ID[lid].title})
    _write(stac_dir / "catalog.json", cat)
    written.append(stac_dir / "catalog.json")
    for lid, info in manifest["layers"].items():
        layer = LAYER_BY_ID[lid]
        b = info["bbox"]
        coll = {
            "type": "Collection", "stac_version": STAC_VERSION, "stac_extensions": [EXT_TABLE],
            "id": lid, "title": layer.title, "description": layer.description, "license": layer.license,
            "extent": {"spatial": {"bbox": [b]}, "temporal": {"interval": [[created, None]]}},
            "providers": [{"name": layer.provider, "roles": ["producer"], "url": layer.provider_url}],
            "summaries": {"nilegeo:dataset_version": [version]},
            "links": [{"rel": "root", "href": "../catalog.json", "type": "application/json"},
                      {"rel": "parent", "href": "../catalog.json", "type": "application/json"},
                      {"rel": "self", "href": "./collection.json", "type": "application/json"},
                      {"rel": "item", "href": f"./{lid}-item.json", "type": "application/geo+json"},
                      {"rel": "license", "href": layer.license_url, "title": f"{layer.provider} licence ({layer.license})"}],
        }
        _write(stac_dir / lid / "collection.json", coll)
        item = {
            "type": "Feature", "stac_version": STAC_VERSION, "stac_extensions": [EXT_PROJ, EXT_FILE, EXT_TABLE],
            "id": f"{lid}-{version}", "collection": lid, "bbox": b, "geometry": _polygon(b),
            "properties": {"datetime": created, "proj:code": "EPSG:4326", "nilegeo:dataset_version": version,
                           "nilegeo:feature_count": info["rows"]},
            "assets": {"data": {
                "href": f"../../parquet/{lid}.parquet", "type": PARQUET_TYPE, "roles": ["data"],
                "title": f"{layer.title} (GeoParquet 1.1)", "file:checksum": "1220" + info["sha256"], "file:size": info["bytes"],
                "table:columns": columns[lid], "table:row_count": info["rows"],
            }},
            "links": [{"rel": "root", "href": "../catalog.json", "type": "application/json"},
                      {"rel": "collection", "href": "./collection.json", "type": "application/json"},
                      {"rel": "parent", "href": "./collection.json", "type": "application/json"},
                      {"rel": "self", "href": f"./{lid}-item.json", "type": "application/geo+json"}],
        }
        _write(stac_dir / lid / f"{lid}-item.json", item)
        written += [stac_dir / lid / "collection.json", stac_dir / lid / f"{lid}-item.json"]
    return written
