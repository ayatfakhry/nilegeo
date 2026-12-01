import json

import pytest

dagster = pytest.importorskip("dagster")


def test_dagster_materializes_all_assets_and_checks_pass(tmp_path, source_dir, built):
    from nilegeo.orchestration import NileGeoConfig, catalog, layer_assets, parquet_matches_manifest, row_accounting
    result = dagster.materialize(
        [*layer_assets, catalog, row_accounting, parquet_matches_manifest],
        resources={"nilegeo": NileGeoConfig(data_dir=str(tmp_path), source_dir=str(source_dir))})
    assert result.success
    checks = result.get_asset_check_evaluations()
    assert {c.check_name for c in checks} == {"row_accounting", "parquet_matches_manifest"} and all(c.passed for c in checks)
    m = json.loads((tmp_path / "manifest.json").read_text())
    assert len(m["layers"]) == 8
    # same inputs through the plain pipeline give the same dataset version
    assert m["version"] == built[1]["version"]


def test_definitions_load():
    from nilegeo.orchestration import defs
    keys = {k.to_user_string() for k in defs.resolve_asset_graph().get_all_asset_keys()}
    assert keys == {"populated_places", "rivers", "lakes", "admin1", "airports", "ports", "hospitals", "railway_stations", "catalog"}
