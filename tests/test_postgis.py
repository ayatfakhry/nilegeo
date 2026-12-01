"""PostGIS backend. Runs only when NILEGEO_TEST_DSN points at a database with PostGIS available;
CI provides one. Checks that PostGIS returns the same answers as the GeoParquet/DuckDB backend."""
import os

import pytest
import shapely
from fastapi.testclient import TestClient

pytestmark = pytest.mark.skipif(not os.environ.get("NILEGEO_TEST_DSN"), reason="NILEGEO_TEST_DSN not set")


@pytest.fixture(scope="module")
def clients(built):
    from nilegeo.api import create_app
    from nilegeo.postgis import load
    dsn = os.environ["NILEGEO_TEST_DSN"]
    res = load(built[0], dsn)
    assert res["dataset_version"] == built[1]["version"]
    return TestClient(create_app(built[0])), TestClient(create_app(built[0], dsn=dsn)), res


def _same_features(a, b):
    assert [f["id"] for f in a] == [f["id"] for f in b]
    for fa, fb in zip(a, b):
        assert fa["properties"] == fb["properties"]
        assert shapely.from_geojson(__import__("json").dumps(fa["geometry"])).equals_exact(
            shapely.from_geojson(__import__("json").dumps(fb["geometry"])), 1e-9)


def test_backend_names(clients):
    duck, pg, _ = clients
    assert duck.get("/health").json()["backend"] == "geoparquet+duckdb"
    assert pg.get("/health").json()["backend"] == "postgis"


@pytest.mark.parametrize("path,params", [
    ("/v1/collections/populated_places/items", {}),
    ("/v1/collections/populated_places/items", {"bbox": "31,29,32,31"}),
    ("/v1/collections/populated_places/items", {"q": "ai"}),
    ("/v1/collections/populated_places/items", {"iso_a2": "EG", "limit": 2, "offset": 1}),
    ("/v1/collections/lakes/items", {}),
    ("/v1/collections/lakes/items", {"bbox": "30.45,25.45,30.55,25.55"}),
    ("/v1/collections/lakes/items", {"bbox": "30.0,25.0,30.1,25.1"}),
    ("/v1/collections/admin1/items", {"bbox": "31.1,30.0,31.2,30.1"}),
    ("/v1/collections/rivers/items", {"q": "nile"}),
    ("/v1/collections/hospitals/items", {"emergency": "yes"}),
    ("/v1/collections/railway_stations/items", {"station": "subway"}),
])
def test_items_parity(clients, path, params):
    duck, pg, _ = clients
    a, b = duck.get(path, params=params).json(), pg.get(path, params=params).json()
    assert a["numberMatched"] == b["numberMatched"] and a["numberReturned"] == b["numberReturned"]
    _same_features(a["features"], b["features"])


def test_item_and_near_parity(clients):
    duck, pg, _ = clients
    for p in ("/v1/collections/populated_places/items/1", "/v1/collections/hospitals/items/node/10"):
        a, b = duck.get(p).json(), pg.get(p).json()
        _same_features([a], [b])
    assert pg.get("/v1/collections/hospitals/items/node/999").status_code == 404
    for params in ({"lon": 31.2357, "lat": 30.0444, "radius_km": 60},
                   {"lon": 31.24, "lat": 30.05, "collection": "railway_stations", "radius_km": 5}):
        a, b = duck.get("/v1/near", params=params).json()["features"], pg.get("/v1/near", params=params).json()["features"]
        assert [f["id"] for f in a] == [f["id"] for f in b]
        for fa, fb in zip(a, b):  # spherical distance: PostGIS and the Python formula use slightly different radii
            assert fa["properties"]["distance_km"] == pytest.approx(fb["properties"]["distance_km"], rel=1e-3)


def test_loader_is_idempotent_and_rejects_stale_dataset(built, clients):
    import psycopg
    from nilegeo.api import create_app
    from nilegeo.postgis import load
    dsn = os.environ["NILEGEO_TEST_DSN"]
    assert load(built[0], dsn)["rows"] == clients[2]["rows"]
    with psycopg.connect(dsn) as con:
        con.execute("UPDATE nilegeo.meta SET dataset_version = 'stale'")
    with pytest.raises(RuntimeError, match="load-postgis"):
        create_app(built[0], dsn=dsn)
    load(built[0], dsn)
