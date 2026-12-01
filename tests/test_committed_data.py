"""Checks on the data directory shipped in the repository."""
import json
from pathlib import Path

import pytest

from nilegeo.ingest import content_sha256, sha256_file

DATA = Path(__file__).resolve().parents[1] / "data"


@pytest.mark.skipif(not (DATA / "manifest.json").exists(), reason="no shipped data")
def test_shipped_parquet_matches_manifest():
    m = json.loads((DATA / "manifest.json").read_text())
    assert len(m["layers"]) == 8
    for info in m["layers"].values():
        assert sha256_file(DATA / info["path"]) == info["sha256"]
        assert content_sha256(DATA / info["path"]) == info["content_sha256"]


@pytest.mark.skipif(not (DATA / "manifest.json").exists(), reason="no shipped data")
def test_shipped_quality_report_accounts_for_every_feature():
    q = json.loads((DATA / "reports/quality.json").read_text())
    for l in q["layers"]:
        assert l["features_read"] == l["features_kept"] + l["outside_region"] + sum(l["rejected"].values())
