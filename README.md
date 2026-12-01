# nilegeo

A small data platform for Nile Basin vector data. It pulls open data from pinned sources, validates every feature, writes GeoParquet, publishes a STAC catalog, and serves the layers through a versioned HTTP API, from GeoParquet files or from PostGIS.

It is built to show the pieces of a geospatial data pipeline that usually matter in production: reproducible inputs, explicit data-quality rules, columnar storage with spatial pruning, a standards-based catalog, an API with tests, and CI that rebuilds the data and checks it.

## What is in the data

Eight layers. Six come from [Natural Earth](https://www.naturalearthdata.com/) 1:10m (public domain), pinned to a commit of the upstream repository and clipped to a Nile Basin region box (lon 21 to 44, lat -5 to 32). Two come from [OpenStreetMap](https://www.openstreetmap.org/copyright) (ODbL) for Egypt, as stored Overpass snapshots.

| Layer | Features | Source file |
|---|---|---|
| populated_places | 346 | ne_10m_populated_places_simple |
| admin1 (governorates, provinces) | 310 | ne_10m_admin_1_states_provinces |
| rivers | 66 | ne_10m_rivers_lake_centerlines |
| lakes | 29 | ne_10m_lakes |
| airports | 29 | ne_10m_airports |
| ports | 16 | ne_10m_ports |
| hospitals (OSM, Egypt) | 587 | `amenity=hospital` |
| railway_stations (OSM, Egypt) | 406 | `railway=station`, includes Cairo metro |

Dataset version `d8a585b91c68` is a hash of the layers' contents (every column value, geometry as WKB), so it does not depend on which pyarrow version wrote the files. Running the build twice on the same inputs gives byte-identical Parquet with the same library versions; across versions the file bytes can differ while the content hashes stay equal.

## Pipeline

```
fetch  ->  validate  ->  GeoParquet 1.1  ->  STAC 1.1  ->  manifest + quality report
```

1. **Fetch.** Downloads from a commit-pinned URL. The first run records a SHA-256 per file in `sources.lock.json`. Later runs fail if the bytes change.
2. **Validate.** Each feature is checked for geometry presence and type, WGS84 coordinate range, validity, the region, required fields and duplicate ids. Invalid polygons are repaired and counted. Other failures are rejected and counted by reason. Nothing is dropped silently: for every layer, `read = kept + outside_region + rejected` (a test asserts it). The report is in `data/reports/quality.json` and served at `/v1/quality`.
3. **Store.** GeoParquet 1.1: WKB geometry, a `bbox` struct column declared as the covering in the file metadata, zstd compression, rows ordered along a Z-order curve so row groups hold nearby features.
4. **Catalog.** Static STAC 1.1 catalog with one collection and one item per layer, using the projection, file and table extensions. Asset links are relative, so the folder can be hosted as-is on object storage or static hosting. Checksums in the items match the files.
5. **Serve.** FastAPI reads the Parquet files with DuckDB. Bounding-box queries use the covering column, then lines and polygons are refined with an exact intersection test.

Rivers have no id upstream. They get a stable id from a hash of name and geometry.

**OpenStreetMap layers.** OSM changes every day, so these are snapshots, not pinned downloads. The Overpass response is stored in `data/snapshots/`, with its SHA-256, the query and the OSM database timestamp in `sources.lock.json`. Builds read the stored snapshot and fail if it no longer matches the lock. The stored snapshots keep only the tags the pipeline can use: contact details (phone, email, website, social links) and free-text notes were removed, because they belong to third parties and the layers do not use them. `nilegeo build --refresh-osm` takes a new snapshot. Ways and relations are reduced to Overpass's centre point. Features with no `name`, `name:en` or `name:ar` are rejected and counted (49 hospitals, 121 stations in this snapshot; 8 and 13 take their name from `name:en` or `name:ar`).

## PostGIS backend

The same layers can be loaded into PostGIS and served from it. The API returns the same answers from either backend.

```bash
pip install -e ".[postgis]"
export NILEGEO_DSN=postgresql://user:pass@localhost:5432/nile
nilegeo load-postgis          # replaces schema "nilegeo": tables, GiST indexes, dataset version row
nilegeo serve                 # reads NILEGEO_DSN, GET /health shows "backend": "postgis"
```

The loader runs in one transaction, creates `geometry(Geometry, 4326)` columns with GiST indexes, checks row counts against the manifest, and records the dataset version. The API refuses to start if the database holds a different dataset version than `data/manifest.json`. With PostGIS, paging, counting and exact bounding-box intersection happen in SQL.

Once the data is in the database you can use it for spatial SQL, for example hospitals per governorate:

```sql
SELECT a.name, count(*) FROM nilegeo.admin1 a
JOIN nilegeo.hospitals h ON ST_Contains(a.geom, h.geom)
WHERE a.admin = 'Egypt' GROUP BY a.name ORDER BY 2 DESC;   -- Al Qahirah 192, Al Jizah 88, Al Iskandariyah 59
```

## Orchestration (Dagster)

`src/nilegeo/orchestration.py` defines the pipeline as Dagster assets: one asset per layer (with row, reject and checksum metadata), a `catalog` asset that writes the manifest, quality report and STAC catalog, and two asset checks on the catalog (`row_accounting`, `parquet_matches_manifest`).

```bash
pip install -e ".[orchestration]"
dagster dev -m nilegeo.orchestration
```

Materialising all assets on the real data gives the same dataset version as `nilegeo build` (`d8a585b91c68`), and a test does the same on the fixtures. The plain CLI and Dagster call the same `pipeline.build_one` and `pipeline.finalize` functions.

## Reading the data without the API

The GeoParquet files are plain files, so a client can query them over HTTP with range requests. After `nilegeo site` and any static host (or an S3 bucket):

```python
import duckdb
con = duckdb.connect(); con.execute("INSTALL httpfs; LOAD httpfs")
con.execute("""SELECT count(*) FROM read_parquet('https://HOST/parquet/hospitals.parquet')
               WHERE bbox.xmin BETWEEN 31 AND 32 AND bbox.ymin BETWEEN 29.5 AND 30.5""").fetchall()
```

I ran this against the assembled site on a local HTTP server (282 hospitals in that box, about 0.5 s). The bbox covering column lets the reader skip row groups it does not need. This is a manual check, not part of the test suite.

## Benchmark

`python scripts/benchmark.py --data data --dsn $NILEGEO_DSN` times common queries in-process (60 runs each, no network) on the shipped data. The run below used a 1-core machine with PostgreSQL 16 / PostGIS 3.5 on the same host and the PostGIS backend's connection pool. Three consecutive runs agreed within about 10%.

| Query | DuckDB p50 / p95 (ms) | PostGIS p50 / p95 (ms) |
|---|---|---|
| items, bbox around Cairo (places) | 5.3 / 6.7 | 2.6 / 3.0 |
| items, bbox Nile Delta (admin1 polygons) | 20.6 / 21.8 | 13.9 / 14.7 |
| items, name search 'nile' (rivers) | 12.1 / 13.2 | 9.1 / 10.7 |
| near Cairo, 20 km (hospitals) | 11.3 / 12.1 | 3.8 / 4.8 |
| single feature by id | 3.9 / 4.5 | 2.1 / 2.4 |

An earlier run, before the pool existed and in a different session, had DuckDB ahead (2 to 10 ms against 5 to 16 ms). Absolute times depend on the machine, so read the table as a comparison within one run. PostGIS gains from the pool and from pushing the filter into SQL, while the DuckDB path converts every matching row to GeoJSON in Python. At about 1,800 features none of this matters in practice. It says nothing about large datasets.

## Contract testing

`tests/test_openapi_fuzz.py` generates requests from the API's OpenAPI schema with Schemathesis and checks every response against the schema (status codes, content type, body shape) and that nothing returns a 5xx. It found two real problems in an earlier version: the 400 and 404 responses were not declared in the schema, and `/v1/near` accepted any collection name and answered 400 instead of declaring the allowed values. Both are fixed. The check that flags a 4xx for a schema-valid request is switched off, because a valid-looking collection id or bounding box can still be unknown or reversed. I also ran 400 generated cases per endpoint on the real data against each backend with no failures.

## Comparing dataset versions

`nilegeo diff OLD_DATA_DIR` lists added, removed, property-changed and geometry-changed features per layer against another built data directory. It is useful after `--refresh-osm`.

## Hosting the catalog (GitHub Pages)

`nilegeo site --out _site --base-url https://<user>.github.io/<repo>` assembles the STAC catalog, GeoParquet files, reports and a landing page with a STAC Browser link. Links are relative, so the folder works on any static host or object store. `.github/workflows/pages.yml` does this on GitHub Pages. It runs only when started by hand from the Actions tab, after the repository's Pages source is set to "GitHub Actions".

## Run it

```bash
pip install -e ".[dev]"   # includes pytest, PostGIS driver, Schemathesis and stac-validator
nilegeo build          # fetch, validate, write data/
nilegeo verify         # check files against the manifest
nilegeo serve          # http://127.0.0.1:8000/docs
pytest -q
```

The repository already contains the built `data/` directory, so `nilegeo serve` works without a download. `data/raw/` is not committed.

Docker: `docker compose up --build api`, or `docker compose --profile postgis up --build` for the PostGIS version (API on port 8001).

## API

| Endpoint | Purpose |
|---|---|
| `GET /health` | status, dataset version, backend |
| `GET /v1/collections` | layers, counts, extents, filters |
| `GET /v1/collections/{id}` | one layer |
| `GET /v1/collections/{id}/items?bbox=&q=&limit=&offset=&<filter>=` | GeoJSON features, paginated |
| `GET /v1/collections/{id}/items/{feature_id}` | one feature |
| `GET /v1/near?lon=&lat=&radius_km=&collection=` | nearest places, airports, ports, hospitals or stations by great-circle distance |
| `GET /v1/quality` | validation report |

```bash
curl 'localhost:8000/v1/near?lon=31.2357&lat=30.0444&radius_km=60'
curl 'localhost:8000/v1/near?lon=31.2357&lat=30.0444&collection=hospitals&radius_km=2'
curl 'localhost:8000/v1/collections/rivers/items?q=nile'
curl 'localhost:8000/v1/collections/admin1/items?bbox=30,29,32,31&limit=5'
```

Responses under `/v1` carry an `ETag` derived from the dataset version and the request, with `Cache-Control: public, max-age=300`, and a matching `If-None-Match` gets a 304. Inputs are validated: malformed or out-of-range bounding boxes, unknown filters and oversized limits return 400 or 422. Filter values are bound parameters, never concatenated into SQL.

## How it was checked

- 44 tests (29 run without a database): validation counts against a hand-built fixture with known bad rows, polygon repair, OSM conversion (centre points, name fallback, rejects), GeoParquet metadata, deterministic output, checksum and snapshot lock behaviour, STAC link and checksum integrity, site assembly, API results against brute-force geometry tests, pagination, error handling, an injection attempt, great-circle distances, ETag handling, OpenAPI contract fuzzing, dataset diffing, and the Dagster definitions (materialised with their checks). The 15 PostGIS test cases need `NILEGEO_TEST_DSN` and compare the PostGIS backend with the DuckDB backend, including loader idempotence and the stale-dataset check.
- On the real data, 200 random bounding-box queries across all eight layers and 40 random nearest-feature queries returned identical results from both backends (PostGIS 16 with PostGIS 3.5, run locally).
- The shipped GeoParquet files load in GeoPandas with CRS OGC:CRS84 and all geometries valid.
- Every STAC file (17) passes `stac-validator` against the official STAC 1.1 schemas and extensions. The assembled site serves the catalog and assets over HTTP with working links.
- Rebuilding from the lock file and snapshots reproduces the shipped content hashes and dataset version (file bytes are checked separately by `nilegeo verify`, because they depend on the Parquet writer version). CI repeats this on Python 3.10 to 3.12, loads PostGIS from a service container and serves from it.

## Limits

- Natural Earth 1:10m is generalised cartographic data. It is not survey-grade and not suitable for engineering or cadastral work. The region is a bounding box, not the hydrological basin, so it includes parts of neighbouring countries.
- OSM completeness varies across Egypt. The two OSM layers are a snapshot taken on 1 December 2026 and are not a complete register of hospitals or stations.
- With DuckDB the items endpoint loads matching features into memory before paging. PostGIS pages in SQL.
- There is no authentication or rate limiting. The PostGIS backend uses a connection pool (`NILEGEO_POOL_MAX`, default 8) with no read replicas or retry logic.
- The Dockerfile, compose file and the GitHub Actions workflows have not been run in the environment where this was built (no Docker or GitHub runner). The PostGIS path was tested against a local PostgreSQL 16 / PostGIS 3.5.

## Layout

```
src/nilegeo/   config, ingest, osm, validate, geoparquet, stac, pipeline, orchestration, backends, postgis, diff, site, api, cli
tests/         fixtures and tests
data/          parquet/, stac/, reports/, snapshots/ (OSM), manifest.json, sources.lock.json
```

## Licence

Code: MIT. Data: Natural Earth (public domain); OpenStreetMap contributors (ODbL).
