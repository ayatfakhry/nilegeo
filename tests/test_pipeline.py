import json

import pyarrow.parquet as pq
import pytest
import shapely

from nilegeo import pipeline
from nilegeo.geoparquet import read_geo_metadata
from nilegeo.ingest import ChecksumMismatch, fetch_layer, sha256_file
from nilegeo.config import LAYER_BY_ID


def quality(root):
    return {l["layer"]: l for l in json.loads((root / "reports/quality.json").read_text())["layers"]}


def test_validation_counts_places(built):
    root, _ = built
    q = quality(root)["populated_places"]
    assert q["features_read"] == 9
    assert q["features_kept"] == 4  # Cairo, Giza, Aswan, first "Dup"
    assert q["outside_region"] == 1  # Paris
    assert q["rejected"] == {"duplicate_id": 1, "missing_required_field": 1, "missing_geometry": 1, "coordinates_out_of_range": 1}
    assert q["features_read"] == q["features_kept"] + q["outside_region"] + sum(q["rejected"].values())


def test_osm_conversion_and_report(built):
    root, _ = built
    q = quality(root)["hospitals"]
    assert q["features_read"] == 4 and q["features_kept"] == 2
    assert q["rejected"] == {"missing_required_field": 1, "missing_geometry": 1}
    assert q["warnings"] == {"name_from_other_tag": 1, "geometry_from_way_or_relation_center": 1}
    assert q["features_read"] == q["features_kept"] + q["outside_region"] + sum(q["rejected"].values())


def test_osm_snapshot_lock(tmp_path):
    from nilegeo.config import LAYER_BY_ID
    from nilegeo.osm import fetch_osm_snapshot
    layer = LAYER_BY_ID["hospitals"]
    snap, lock = tmp_path / "snap", tmp_path / "lock.json"
    snap.mkdir()
    (snap / layer.snapshot_file).write_text('{"osm3s": {"timestamp_osm_base": "T1"}, "elements": []}')
    fetch_osm_snapshot(layer, snap, lock)  # no network: snapshot exists
    entry = json.loads(lock.read_text())["hospitals"]
    assert entry["osm_base"] == "T1" and entry["license"] == "ODbL-1.0" and "amenity" in entry["query"]
    (snap / layer.snapshot_file).write_text('{"elements": []}')
    with pytest.raises(ChecksumMismatch):
        fetch_osm_snapshot(layer, snap, lock)


def test_invalid_polygon_is_repaired_not_dropped(built):
    root, _ = built
    q = quality(root)["lakes"]
    assert q["geometries_repaired"] == 1 and q["features_kept"] == 2
    t = pq.read_table(root / "parquet/lakes.parquet").to_pylist()
    assert all(shapely.from_wkb(r["geometry"]).is_valid for r in t)


def test_geoparquet_metadata_and_bbox_column(built):
    root, _ = built
    meta = read_geo_metadata(root / "parquet/populated_places.parquet")
    assert meta["version"] == "1.1.0" and meta["primary_column"] == "geometry"
    col = meta["columns"]["geometry"]
    assert col["encoding"] == "WKB" and col["geometry_types"] == ["Point"]
    for r in pq.read_table(root / "parquet/populated_places.parquet").to_pylist():
        g = shapely.from_wkb(r["geometry"])
        assert (r["bbox"]["xmin"], r["bbox"]["ymin"]) == (g.x, g.y)
    assert col["bbox"] == [31.0, 24.09, 32.9, 30.04]


def test_line_ids_are_stable_hashes(built, source_dir):
    root, m = built
    ids = [r["id"] for r in pq.read_table(root / "parquet/rivers.parquet").to_pylist()]
    assert len(ids) == 1 and len(ids[0]) == 12
    again = pipeline.run(root.parent / "again", source_dir=source_dir, created="2026-01-01T00:00:00Z")
    assert again["version"] == m["version"]  # deterministic: same inputs, same bytes


def test_manifest_checksums(built):
    root, m = built
    for lid, info in m["layers"].items():
        assert sha256_file(root / info["path"]) == info["sha256"]


def test_stac_links_resolve_and_checksum_matches(built):
    root, m = built
    stac = root / "stac"
    cat = json.loads((stac / "catalog.json").read_text())
    assert cat["stac_version"] == "1.1.0"
    children = [l for l in cat["links"] if l["rel"] == "child"]
    assert len(children) == len(m["layers"])
    for l in children:
        cpath = (stac / l["href"]).resolve()
        coll = json.loads(cpath.read_text())
        assert coll["type"] == "Collection" and coll["license"] == LAYER_BY_ID[coll["id"]].license
        item_link = next(x for x in coll["links"] if x["rel"] == "item")
        item = json.loads((cpath.parent / item_link["href"]).read_text())
        asset = item["assets"]["data"]
        target = (cpath.parent / asset["href"]).resolve()
        assert target.exists()
        assert asset["file:checksum"] == "1220" + sha256_file(target)
        assert item["properties"]["proj:code"] == "EPSG:4326"
        assert item["geometry"]["type"] == "Polygon" and len(item["bbox"]) == 4
        assert asset["table:row_count"] == m["layers"][item["collection"]]["rows"]


def test_empty_result_fails_loudly(tmp_path, source_dir):
    empty = tmp_path / "e"
    empty.mkdir()
    layer = LAYER_BY_ID["ports"]
    (empty / layer.source_file).write_text('{"type":"FeatureCollection","features":[]}')
    with pytest.raises(RuntimeError):
        pipeline.build_layer(layer, pipeline.load_features(empty / layer.source_file), tmp_path / "out")


def test_lock_file_detects_changed_source(tmp_path):
    layer = LAYER_BY_ID["ports"]
    raw, lock = tmp_path / "raw", tmp_path / "lock.json"
    raw.mkdir()
    (raw / layer.source_file).write_text("v1")
    fetch_layer(layer, raw, lock)  # records checksum, no download since file exists
    assert json.loads(lock.read_text())["ports"]["sha256"] == sha256_file(raw / layer.source_file)
    (raw / layer.source_file).write_text("v2")
    with pytest.raises(ChecksumMismatch):
        fetch_layer(layer, raw, lock)


def test_site_keeps_stac_links_valid(built, tmp_path):
    from nilegeo.site import build_site
    root, m = built
    out = build_site(root, tmp_path / "site", "https://example.github.io/nilegeo")
    assert (out / "index.html").exists() and (out / ".nojekyll").exists()
    stac = out / "stac"
    for coll_path in stac.glob("*/collection.json"):
        item = json.loads(next(coll_path.parent.glob("*-item.json")).read_text())
        assert (coll_path.parent / item["assets"]["data"]["href"]).resolve().exists()
    assert "stac-browser" in (out / "index.html").read_text()


def test_diff_detects_changes(built, source_dir, tmp_path):
    import json as _json
    import shutil
    from nilegeo.diff import diff_datasets
    root, m = built
    assert all(r["status"] == "unchanged" for r in diff_datasets(root, root)["layers"].values())
    src2 = tmp_path / "src2"
    shutil.copytree(source_dir, src2)
    f = src2 / "ne_10m_populated_places_simple.geojson"
    d = _json.loads(f.read_text())
    d["features"] = [x for x in d["features"] if x["properties"].get("ne_id") != 3]          # remove Aswan
    for x in d["features"]:
        if x["properties"].get("ne_id") == 1:
            x["properties"]["pop_max"] = 5                                                        # change a property
        if x["properties"].get("ne_id") == 2:
            x["geometry"]["coordinates"] = [31.3, 30.0]                                           # move Giza
    d["features"].append({"type": "Feature", "properties": {"ne_id": 99, "name": "New", "adm0name": "Egypt"}, "geometry": {"type": "Point", "coordinates": [30.0, 28.0]}})
    f.write_text(_json.dumps(d))
    new_root = tmp_path / "new"
    pipeline.run(new_root, source_dir=src2, created="2026-01-02T00:00:00Z")
    r = diff_datasets(root, new_root)["layers"]["populated_places"]
    assert r["added"] == ["99"] and r["removed"] == ["3"] and r["changed_properties"] == ["1"] and r["geometry_changed"] == ["2"]
    assert diff_datasets(root, new_root)["layers"]["lakes"]["status"] == "unchanged"
