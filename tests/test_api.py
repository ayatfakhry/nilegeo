import pytest
import shapely
from fastapi.testclient import TestClient

from nilegeo.api import create_app, haversine_km


@pytest.fixture(scope="module")
def client(built):
    return TestClient(create_app(built[0]))


def test_health_and_collections(client, built):
    h = client.get("/health").json()
    assert h["status"] == "ok" and h["dataset_version"] == built[1]["version"]
    cols = {c["id"]: c for c in client.get("/v1/collections").json()["collections"]}
    assert set(cols) == set(built[1]["layers"]) and cols["populated_places"]["feature_count"] == 4


def test_items_bbox_matches_brute_force(client):
    r = client.get("/v1/collections/populated_places/items", params={"bbox": "31,29,32,31"}).json()
    assert sorted(f["properties"]["name"] for f in r["features"]) == ["Cairo", "Dup", "Giza"]
    assert r["numberMatched"] == 3


def test_polygon_bbox_is_refined_exactly(client):
    # bowtie lake bbox covers (30,25)-(31,26); a query box in a corner the repaired shape does not touch
    # still must be consistent with the exact geometry, not just the bbox
    all_ = client.get("/v1/collections/lakes/items").json()["features"]
    for bb in ("30.0,25.0,30.1,25.1", "30.45,25.45,30.55,25.55", "30.9,25.9,31,26"):
        x0, y0, x1, y1 = map(float, bb.split(","))
        want = {f["id"] for f in all_ if shapely.geometry.shape(f["geometry"]).intersects(shapely.box(x0, y0, x1, y1))}
        got = {f["id"] for f in client.get("/v1/collections/lakes/items", params={"bbox": bb}).json()["features"]}
        assert got == want


def test_pagination(client):
    p1 = client.get("/v1/collections/populated_places/items", params={"limit": 2}).json()
    assert p1["numberReturned"] == 2 and p1["numberMatched"] == 4
    nxt = next(l["href"] for l in p1["links"] if l["rel"] == "next")
    p2 = client.get(nxt).json()
    assert p2["numberReturned"] == 2 and not any(l["rel"] == "next" for l in p2["links"])
    ids = [f["id"] for f in p1["features"] + p2["features"]]
    assert len(set(ids)) == 4


def test_filters_and_search(client):
    r = client.get("/v1/collections/populated_places/items", params={"q": "ai"}).json()
    assert [f["properties"]["name"] for f in r["features"]] == ["Cairo"]
    r = client.get("/v1/collections/populated_places/items", params={"iso_a2": "EG"}).json()
    assert r["numberMatched"] == 4
    assert client.get("/v1/collections/populated_places/items", params={"iso_a2": "FR"}).json()["numberMatched"] == 0


def test_single_item_and_errors(client):
    f = client.get("/v1/collections/populated_places/items/1").json()
    assert f["properties"]["name"] == "Cairo" and f["geometry"]["type"] == "Point"
    assert client.get("/v1/collections/populated_places/items/999").status_code == 404
    assert client.get("/v1/collections/nope").status_code == 404
    assert client.get("/v1/collections/lakes/items", params={"bbox": "5,5,1,1"}).status_code == 400
    assert client.get("/v1/collections/lakes/items", params={"bbox": "a,b"}).status_code == 400
    assert client.get("/v1/collections/lakes/items", params={"limit": 100000}).status_code == 422
    assert client.get("/v1/collections/lakes/items", params={"bogus": 1}).status_code == 400


def test_sql_injection_is_inert(client):
    r = client.get("/v1/collections/populated_places/items", params={"q": "'; DROP TABLE x; --"})
    assert r.status_code == 200 and r.json()["numberMatched"] == 0


def test_near(client):
    r = client.get("/v1/near", params={"lon": 31.2357, "lat": 30.0444, "radius_km": 20}).json()
    names = [f["properties"]["name"] for f in r["features"]]
    assert names == ["Cairo", "Giza"]
    d = r["features"][0]["properties"]["distance_km"]
    assert d == pytest.approx(haversine_km(31.2357, 30.0444, 31.24, 30.04), abs=1e-3)
    assert client.get("/v1/near", params={"lon": 0, "lat": 0, "collection": "lakes"}).status_code == 422


def test_osm_layers(client):
    h = client.get("/v1/collections/hospitals/items").json()
    names = sorted(f["properties"]["name"] for f in h["features"])
    assert names == ["Aswan General", "Heart Institute"]
    f = client.get("/v1/collections/hospitals/items/way/11").json()  # ids contain a slash
    assert f["properties"]["osm_type"] == "way" and f["geometry"]["coordinates"] == [32.89, 24.09]
    r = client.get("/v1/near", params={"lon": 31.24, "lat": 30.05, "collection": "railway_stations", "radius_km": 5}).json()
    assert [x["properties"]["name"] for x in r["features"]] == ["Sadat", "Ramses"]
    assert client.get("/v1/collections/railway_stations/items", params={"station": "subway"}).json()["numberMatched"] == 1
    assert client.get("/v1/collections").json()["collections"][-1]["license"] == "ODbL-1.0"


def test_haversine_known_distance():
    # Cairo to Aswan is about 682 km great-circle
    assert 670 < haversine_km(31.2357, 30.0444, 32.8998, 24.0889) < 695
    assert haversine_km(0, 0, 0, 0) == 0


def test_quality_endpoint(client):
    q = client.get("/v1/quality").json()
    assert {l["layer"] for l in q["layers"]} >= {"lakes", "rivers"}


def test_etag_and_conditional_get(client):
    r = client.get("/v1/collections/lakes/items")
    etag = r.headers["etag"]
    assert r.headers["cache-control"] == "public, max-age=300"
    again = client.get("/v1/collections/lakes/items", headers={"If-None-Match": etag})
    assert again.status_code == 304 and again.content == b""
    other = client.get("/v1/collections/lakes/items", params={"limit": 1})
    assert other.headers["etag"] != etag
    assert "etag" not in client.get("/health").headers
    assert "etag" not in client.get("/v1/collections/nope").headers  # errors are not cached
