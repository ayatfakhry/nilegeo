import json
from pathlib import Path

import pytest

from nilegeo import pipeline
from nilegeo.config import LAYERS


def pt(i, name, lon, lat, **kw):
    props = {"ne_id": i, "name": name, "adm0name": "Egypt", "iso_a2": "EG", "featurecla": "Admin-1 capital",
             "type": "major", "iata_code": "XXX", "pop_max": 1000, "pop_min": 900, **kw}
    return {"type": "Feature", "properties": props, "geometry": {"type": "Point", "coordinates": [lon, lat]}}


def poly(i, name, x0, y0, x1, y1):
    ring = [[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]
    return {"type": "Feature", "properties": {"ne_id": i, "name": name, "admin": "Egypt", "iso_a2": "EG", "type_en": "Governorate"},
            "geometry": {"type": "Polygon", "coordinates": [ring]}}


def line(name, coords, **kw):
    return {"type": "Feature", "properties": {"name": name, "featurecla": "River", **kw}, "geometry": {"type": "LineString", "coordinates": coords}}


FIXTURE = {
    "ne_10m_populated_places_simple.geojson": [
        pt(1, "Cairo", 31.24, 30.04), pt(2, "Giza", 31.21, 30.01), pt(3, "Aswan", 32.9, 24.09),
        pt(4, "Paris", 2.35, 48.85),                      # outside region
        pt(5, "Dup", 31.0, 30.0), pt(5, "Dup again", 31.1, 30.1),   # duplicate id
        pt(6, "", 31.0, 30.0),                            # missing name
        {"type": "Feature", "properties": {"ne_id": 7, "name": "NoGeom"}, "geometry": None},
        pt(8, "BadRange", 31.0, 95.0),                    # latitude out of range
    ],
    "ne_10m_rivers_lake_centerlines.geojson": [line("Nile", [[32.5, 15.6], [31.2, 30.0]]), line("Far", [[100, 10], [101, 11]])],
    "ne_10m_lakes.geojson": [
        {**poly(1, "Bowtie", 30, 25, 31, 26), "geometry": {"type": "Polygon", "coordinates": [[[30, 25], [31, 26], [31, 25], [30, 26], [30, 25]]]}},  # self-intersecting
        poly(2, "Square", 32, 20, 33, 21)],
    "ne_10m_admin_1_states_provinces.geojson": [poly(1, "Cairo Gov", 31.0, 29.8, 31.6, 30.3), poly(2, "Elsewhere", 100, 0, 101, 1)],
    "ne_10m_airports.geojson": [pt(1, "Cairo Intl", 31.4, 30.12), pt(2, "Heathrow", -0.45, 51.47)],
    "ne_10m_ports.geojson": [pt(1, "Alexandria", 29.9, 31.2)],
}


OSM_FIXTURE = {
    "osm_hospitals.json": {"osm3s": {"timestamp_osm_base": "2026-12-01T00:00:00Z"}, "elements": [
        {"type": "node", "id": 10, "lat": 30.06, "lon": 31.21, "tags": {"amenity": "hospital", "name": "Heart Institute", "name:ar": "معهد القلب", "emergency": "yes"}},
        {"type": "way", "id": 11, "center": {"lat": 24.09, "lon": 32.89}, "tags": {"amenity": "hospital", "name:en": "Aswan General"}},   # name from name:en, centre geometry
        {"type": "node", "id": 12, "lat": 30.0, "lon": 31.0, "tags": {"amenity": "hospital"}},                                           # no name: rejected
        {"type": "relation", "id": 13, "tags": {"amenity": "hospital", "name": "No geometry"}},                                          # no geometry: rejected
    ]},
    "osm_railway_stations.json": {"osm3s": {"timestamp_osm_base": "2026-12-01T00:00:00Z"}, "elements": [
        {"type": "node", "id": 20, "lat": 30.06, "lon": 31.25, "tags": {"railway": "station", "name": "Ramses", "station": "train"}},
        {"type": "node", "id": 21, "lat": 30.04, "lon": 31.24, "tags": {"railway": "station", "name": "Sadat", "station": "subway", "operator": "NAT"}},
    ]},
}


@pytest.fixture(scope="session")
def source_dir(tmp_path_factory):
    d = tmp_path_factory.mktemp("src")
    for name, feats in FIXTURE.items():
        (d / name).write_text(json.dumps({"type": "FeatureCollection", "features": feats}))
    for name, raw in OSM_FIXTURE.items():
        (d / name).write_text(json.dumps(raw))
    return d


@pytest.fixture(scope="session")
def built(tmp_path_factory, source_dir):
    root = tmp_path_factory.mktemp("data")
    manifest = pipeline.run(root, source_dir=source_dir, created="2026-01-01T00:00:00Z")
    return root, manifest
