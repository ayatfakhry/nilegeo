"""Dagster definitions: one asset per layer, a catalog asset, and data-quality asset checks.

    dagster dev -m nilegeo.orchestration

Requires the optional extra: pip install "nilegeo[orchestration]".
"""

import json
from pathlib import Path

from dagster import (AssetCheckResult, AssetExecutionContext, AssetIn, ConfigurableResource, Definitions,
                     MetadataValue, asset, asset_check)

from . import pipeline
from .config import LAYERS
from .ingest import sha256_file


class NileGeoConfig(ConfigurableResource):
    data_dir: str = "data"
    source_dir: str = ""  # optional local directory of source files instead of downloads
    refresh_osm: bool = False

    @property
    def root(self) -> Path:
        return Path(self.data_dir)

    @property
    def sources(self) -> Path | None:
        return Path(self.source_dir) if self.source_dir else None


def _layer_asset(layer):
    @asset(name=layer.id, group_name="layers", description=layer.description, compute_kind="python")
    def _asset(context: AssetExecutionContext, nilegeo: NileGeoConfig) -> dict:
        info, report, columns = pipeline.build_one(layer, nilegeo.root, nilegeo.sources, nilegeo.refresh_osm)
        context.add_output_metadata({
            "rows": info["rows"], "bytes": info["bytes"], "sha256": info["sha256"],
            "read": report["features_read"], "rejected": MetadataValue.json(report["rejected"]),
            "repaired": report["geometries_repaired"],
        })
        return {"info": info, "report": report, "columns": columns}
    return _asset


layer_assets = [_layer_asset(l) for l in LAYERS]


@asset(name="catalog", group_name="publish", ins={l.id: AssetIn(l.id) for l in LAYERS}, compute_kind="python",
       description="Manifest, quality report and STAC 1.1 catalog for the built layers.")
def catalog(context: AssetExecutionContext, nilegeo: NileGeoConfig, **built) -> dict:
    manifest = pipeline.finalize(nilegeo.root, {k: v["info"] for k, v in built.items()},
                                 [v["report"] for v in built.values()], {k: v["columns"] for k, v in built.items()})
    context.add_output_metadata({"dataset_version": manifest["version"], "layers": len(manifest["layers"])})
    return manifest


@asset_check(asset=catalog, name="row_accounting", description="Every source feature is kept, outside the region, or rejected with a reason.")
def row_accounting(nilegeo: NileGeoConfig) -> AssetCheckResult:
    q = json.loads((nilegeo.root / "reports" / "quality.json").read_text())["layers"]
    bad = [l["layer"] for l in q
           if l["features_read"] != l["features_kept"] + l["outside_region"] + sum(l["rejected"].values())]
    return AssetCheckResult(passed=not bad, metadata={"layers_checked": len(q), "unbalanced": MetadataValue.json(bad)})


@asset_check(asset=catalog, name="parquet_matches_manifest", description="Written files match the recorded checksums.")
def parquet_matches_manifest(nilegeo: NileGeoConfig) -> AssetCheckResult:
    m = json.loads((nilegeo.root / "manifest.json").read_text())
    bad = [k for k, i in m["layers"].items() if sha256_file(nilegeo.root / i["path"]) != i["sha256"]]
    return AssetCheckResult(passed=not bad, metadata={"mismatched": MetadataValue.json(bad)})


defs = Definitions(assets=[*layer_assets, catalog], asset_checks=[row_accounting, parquet_matches_manifest],
                   resources={"nilegeo": NileGeoConfig()})
