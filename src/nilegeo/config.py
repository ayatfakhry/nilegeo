"""Pipeline configuration: region, pinned sources and layer schemas."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

# Nile Basin bounding box (minx, miny, maxx, maxy), WGS84 lon/lat.
REGION_BBOX = (21.0, -5.0, 44.0, 32.0)
REGION_NAME = "Nile Basin"

# Natural Earth is public domain. Pinned to a commit so every run reads the same bytes.
NE_COMMIT = "ca96624a56bd078437bca8184e78163e5039ad19"
NE_BASE = f"https://raw.githubusercontent.com/nvkelso/natural-earth-vector/{NE_COMMIT}/geojson"


@dataclass(frozen=True)
class Layer:
    id: str
    title: str
    description: str
    source_file: str
    geometry_family: str  # point | line | polygon
    keep: tuple[str, ...]  # source properties kept, in order
    required: tuple[str, ...] = ("name",)
    id_field: str = "ne_id"  # "" means: derive a stable id from content
    source: str = "ne"  # "ne" (Natural Earth file) or "osm" (Overpass snapshot)
    overpass: str = ""  # Overpass QL selector for osm layers, e.g. nwr["amenity"="hospital"]
    license: str = "CC0-1.0"
    provider: str = "Natural Earth"
    provider_url: str = "https://www.naturalearthdata.com"
    license_url: str = "https://www.naturalearthdata.com/about/terms-of-use/"

    @property
    def snapshot_file(self) -> str:
        return f"osm_{self.id}.json"

    @property
    def url(self) -> str:
        return f"{NE_BASE}/{self.source_file}"


OSM = dict(license="ODbL-1.0", provider="OpenStreetMap contributors", provider_url="https://www.openstreetmap.org/copyright",
           license_url="https://opendatacommons.org/licenses/odbl/1-0/")

LAYERS: tuple[Layer, ...] = (
    Layer("populated_places", "Populated places", "Cities and towns in the Nile Basin region.",
          "ne_10m_populated_places_simple.geojson", "point",
          ("name", "adm0name", "adm1name", "iso_a2", "featurecla", "pop_max", "pop_min", "adm0cap")),
    Layer("rivers", "Rivers and lake centerlines", "River and lake centerlines.",
          "ne_10m_rivers_lake_centerlines.geojson", "line",
          ("name", "name_en", "featurecla", "scalerank", "rivernum"), id_field=""),
    Layer("lakes", "Lakes", "Lake polygons.", "ne_10m_lakes.geojson", "polygon",
          ("name", "name_en", "featurecla", "admin", "scalerank")),
    Layer("admin1", "First-level administrative areas", "States, provinces and governorates.",
          "ne_10m_admin_1_states_provinces.geojson", "polygon",
          ("name", "name_en", "admin", "iso_a2", "iso_3166_2", "type_en", "region", "area_sqkm")),
    Layer("airports", "Airports", "Airports.", "ne_10m_airports.geojson", "point",
          ("name", "abbrev", "iata_code", "gps_code", "type", "featurecla")),
    Layer("ports", "Ports", "Ports.", "ne_10m_ports.geojson", "point",
          ("name", "featurecla", "scalerank")),
    Layer("hospitals", "Hospitals (OpenStreetMap, Egypt)", "Hospitals mapped in OpenStreetMap inside Egypt. Completeness varies by area.",
          "", "point", ("name", "name_en", "name_ar", "operator", "healthcare", "emergency", "osm_type"),
          id_field="osm_ref", source="osm", overpass='nwr["amenity"="hospital"]', **OSM),
    Layer("railway_stations", "Railway and metro stations (OpenStreetMap, Egypt)", "Stations mapped in OpenStreetMap inside Egypt, including Cairo metro. Completeness varies.",
          "", "point", ("name", "name_en", "name_ar", "station", "operator", "osm_type"),
          id_field="osm_ref", source="osm", overpass='nwr["railway"="station"]', **OSM),
)
LAYER_BY_ID = {l.id: l for l in LAYERS}

GEOM_TYPES = {
    "point": {"Point", "MultiPoint"},
    "line": {"LineString", "MultiLineString"},
    "polygon": {"Polygon", "MultiPolygon"},
}


def paths(root: Path) -> dict[str, Path]:
    return {
        "raw": root / "raw",
        "snapshots": root / "snapshots",
        "parquet": root / "parquet",
        "stac": root / "stac",
        "reports": root / "reports",
        "lock": root / "sources.lock.json",
        "manifest": root / "manifest.json",
    }
