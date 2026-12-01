"""Assemble a static site: STAC catalog + GeoParquet files + reports, with relative links preserved."""
from __future__ import annotations

import html
import json
import shutil
from pathlib import Path

from .config import LAYER_BY_ID


def build_site(root: Path, out: Path, base_url: str = "") -> Path:
    root, out = Path(root), Path(out)
    manifest = json.loads((root / "manifest.json").read_text())
    if out.exists():
        shutil.rmtree(out)
    for sub in ("stac", "parquet", "reports"):
        shutil.copytree(root / sub, out / sub)
    shutil.copy(root / "manifest.json", out / "manifest.json")
    (out / ".nojekyll").write_text("")
    rows = "".join(
        f"<tr><td><a href='stac/{lid}/collection.json'>{html.escape(LAYER_BY_ID[lid].title)}</a></td>"
        f"<td>{info['rows']}</td><td>{html.escape(LAYER_BY_ID[lid].license)}</td>"
        f"<td><a href='parquet/{lid}.parquet'>GeoParquet</a></td></tr>"
        for lid, info in manifest["layers"].items())
    browser = ""
    if base_url:
        cat = base_url.rstrip("/") + "/stac/catalog.json"
        browser = f"<p><a href='https://radiantearth.github.io/stac-browser/#/external/{html.escape(cat.split('://', 1)[1])}'>Open in STAC Browser</a></p>"
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Nile Basin open geodata</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{font:16px/1.5 system-ui,sans-serif;max-width:46rem;margin:2rem auto;padding:0 1rem;color:#1a1a1a}}
table{{border-collapse:collapse;width:100%}}td,th{{border-bottom:1px solid #ddd;padding:.4rem;text-align:left}}</style></head>
<body><h1>Nile Basin open geodata</h1>
<p>Dataset version <code>{manifest['version']}</code>. Validated vector layers as GeoParquet 1.1 with a STAC 1.1 catalog.
Sources: Natural Earth (public domain) and OpenStreetMap contributors (ODbL).</p>
<p><a href="stac/catalog.json">STAC catalog</a> · <a href="reports/quality.json">Data-quality report</a> · <a href="manifest.json">Manifest</a></p>
{browser}
<table><tr><th>Layer</th><th>Features</th><th>Licence</th><th>Data</th></tr>{rows}</table>
<p>Data derived from OpenStreetMap is &copy; OpenStreetMap contributors, available under the
<a href="https://opendatacommons.org/licenses/odbl/1-0/">Open Database Licence</a>.</p>
</body></html>
"""
    (out / "index.html").write_text(page)
    return out
