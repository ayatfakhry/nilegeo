"""Versioned feature API (OGC API Features style, GeoJSON out) over GeoParquet/DuckDB or PostGIS."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from pathlib import Path

from typing import Literal

from fastapi import APIRouter, FastAPI, HTTPException, Query, Request, Response

from . import __version__
from .backends import DuckBackend, PostgisBackend, haversine_km  # noqa: F401  (re-exported)
from .config import LAYER_BY_ID

log = logging.getLogger("nilegeo.api")
ERR = {"description": "Error", "content": {"application/json": {"schema": {
    "type": "object", "properties": {"detail": {"type": "string"}}, "required": ["detail"]}}}}
R404 = {404: ERR}
R400 = {400: ERR}
R400_404 = {400: ERR, 404: ERR}
NOT_MODIFIED = {304: {"description": "Not modified (If-None-Match matched)"}}
MAX_LIMIT = 1000
FILTERABLE = {
    "populated_places": ("adm0name", "iso_a2", "featurecla"),
    "rivers": ("featurecla",),
    "lakes": ("admin", "featurecla"),
    "admin1": ("admin", "iso_a2", "type_en"),
    "airports": ("type", "iata_code"),
    "ports": ("featurecla",),
    "hospitals": ("operator", "emergency", "healthcare", "osm_type"),
    "railway_stations": ("station", "operator", "osm_type"),
}
POINT_LAYERS = ("populated_places", "airports", "ports", "hospitals", "railway_stations")


def _parse_bbox(bbox: str | None):
    if bbox is None:
        return None
    try:
        v = [float(x) for x in bbox.split(",")]
    except ValueError:
        raise HTTPException(400, "bbox must be four comma-separated numbers: minx,miny,maxx,maxy")
    if len(v) != 4:
        raise HTTPException(400, "bbox must have four values")
    if not (-180 <= v[0] <= 180 and -180 <= v[2] <= 180 and -90 <= v[1] <= 90 and -90 <= v[3] <= 90):
        raise HTTPException(400, "bbox coordinates out of WGS84 range")
    if v[0] > v[2] or v[1] > v[3]:
        raise HTTPException(400, "bbox min values must not exceed max values")
    return v


def create_app(root: str | Path | None = None, dsn: str | None = None) -> FastAPI:
    root = Path(root or os.environ.get("NILEGEO_DATA", "data"))
    dsn = dsn or os.environ.get("NILEGEO_DSN")
    mpath = root / "manifest.json"
    if not mpath.exists():
        raise FileNotFoundError(f"{mpath} not found; run `nilegeo build` first")
    manifest = json.loads(mpath.read_text())
    quality = json.loads((root / "reports" / "quality.json").read_text())
    store = PostgisBackend(dsn, manifest) if dsn else DuckBackend(root, manifest)

    app = FastAPI(title="Nile Basin geodata API", version=__version__,
                  description="Validated vector layers for the Nile Basin region. Sources: Natural Earth (public domain) "
                              "and OpenStreetMap contributors (ODbL).")
    v1 = APIRouter(prefix="/v1")

    @app.middleware("http")
    async def cache_and_log(request: Request, call_next):
        """The data only changes with a new dataset version, so /v1 responses carry an ETag derived from the
        version and the request, and a matching If-None-Match gets 304. Each request is logged with its duration."""
        started = time.perf_counter()
        etag = None
        if request.method == "GET" and request.url.path.startswith("/v1/"):
            key = f"{manifest['version']}|{request.url.path}|{request.url.query}".encode()
            etag = f'W/"{hashlib.sha1(key).hexdigest()[:16]}"'
            if request.headers.get("if-none-match") == etag:
                return Response(status_code=304, headers={"ETag": etag, "Cache-Control": "public, max-age=300"})
        response = await call_next(request)
        if etag and response.status_code == 200:
            response.headers["ETag"] = etag
            response.headers["Cache-Control"] = "public, max-age=300"
        log.info("%s %s -> %s in %.1f ms", request.method, request.url.path, response.status_code,
                 (time.perf_counter() - started) * 1000)
        return response

    def layer_or_404(cid: str) -> str:
        if cid not in manifest["layers"]:
            raise HTTPException(404, f"unknown collection '{cid}'")
        return cid

    @app.get("/health", tags=["meta"])
    def health():
        return {"status": "ok", "api_version": __version__, "dataset_version": manifest["version"], "backend": store.name}

    @v1.get("/collections", tags=["collections"])
    def collections():
        return {"dataset_version": manifest["version"], "collections": [
            {"id": lid, "title": LAYER_BY_ID[lid].title, "description": LAYER_BY_ID[lid].description,
             "feature_count": info["rows"], "bbox": info["bbox"], "filters": list(FILTERABLE[lid]),
             "license": LAYER_BY_ID[lid].license}
            for lid, info in manifest["layers"].items()]}

    @v1.get("/collections/{cid}", tags=["collections"], responses=R404)
    def collection(cid: str):
        cid = layer_or_404(cid)
        info = manifest["layers"][cid]
        layer = LAYER_BY_ID[cid]
        return {"id": cid, "title": layer.title, "description": layer.description, "feature_count": info["rows"],
                "bbox": info["bbox"], "geometry_types": info["geometry_types"], "properties": list(layer.keep),
                "filters": list(FILTERABLE[cid]), "dataset_version": manifest["version"],
                "license": layer.license, "provider": layer.provider}

    @v1.get("/collections/{cid}/items", tags=["features"], responses=R400_404)
    def items(request: Request, cid: str, bbox: str | None = None,
              q: str | None = Query(None, description="case-insensitive name contains"),
              limit: int = Query(100, ge=1, le=MAX_LIMIT), offset: int = Query(0, ge=0)):
        cid = layer_or_404(cid)
        bb = _parse_bbox(bbox)
        unknown = set(request.query_params) - {"bbox", "q", "limit", "offset"} - set(FILTERABLE[cid])
        if unknown:
            raise HTTPException(400, f"unsupported parameter(s): {', '.join(sorted(unknown))}; "
                                     f"filters for this collection: {', '.join(FILTERABLE[cid])}")
        filters = {k: request.query_params[k] for k in FILTERABLE[cid] if k in request.query_params}
        total, page = store.items(cid, bb, q, filters, limit, offset)
        links = [{"rel": "self", "href": str(request.url)}]
        if offset + limit < total:
            links.append({"rel": "next", "href": str(request.url.include_query_params(offset=offset + limit, limit=limit))})
        return {"type": "FeatureCollection", "numberMatched": total, "numberReturned": len(page),
                "dataset_version": manifest["version"], "features": page, "links": links}

    @v1.get("/collections/{cid}/items/{fid:path}", tags=["features"], responses=R404)
    def item(cid: str, fid: str):
        cid = layer_or_404(cid)
        f = store.item(cid, fid)
        if f is None:
            raise HTTPException(404, f"feature '{fid}' not found in '{cid}'")
        return f

    @v1.get("/near", tags=["search"],
            description="Nearest point features (places, airports, ports, hospitals, stations) by great-circle distance.")
    def near(lon: float = Query(..., ge=-180, le=180), lat: float = Query(..., ge=-90, le=90),
             collection: Literal["populated_places", "airports", "ports", "hospitals", "railway_stations"] = "populated_places", radius_km: float = Query(100, gt=0, le=2000),
             limit: int = Query(10, ge=1, le=100)):
        out = store.near(collection, lon, lat, radius_km, limit)
        return {"type": "FeatureCollection", "numberReturned": len(out), "features": out}

    @v1.get("/quality", tags=["meta"], description="Validation report from the last pipeline run.")
    def quality_report():
        return quality

    app.include_router(v1)
    return app


def app_factory() -> FastAPI:
    return create_app()
