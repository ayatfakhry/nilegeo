from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .config import LAYER_BY_ID


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="nilegeo", description="Nile Basin open geodata platform")
    ap.add_argument("--data", default="data", help="data directory (default: ./data)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="fetch, validate, write GeoParquet and STAC")
    b.add_argument("--layer", action="append", choices=sorted(LAYER_BY_ID), help="limit to a layer (repeatable)")
    b.add_argument("--refresh-osm", action="store_true", help="take a new Overpass snapshot of the OSM layers (slow, needs network)")
    pg = sub.add_parser("load-postgis", help="load the built layers into PostGIS (replaces schema 'nilegeo')")
    pg.add_argument("--dsn", default=os.environ.get("NILEGEO_DSN"), help="PostgreSQL connection string (or set NILEGEO_DSN)")
    df = sub.add_parser("diff", help="compare this data directory with another built one")
    df.add_argument("other", help="path of the other data directory (treated as the older dataset)")
    st = sub.add_parser("site", help="assemble the static site (STAC catalog, GeoParquet, reports) for hosting")
    st.add_argument("--out", default="_site")
    st.add_argument("--base-url", default="", help="public URL of the site, used for the STAC Browser link")
    sub.add_parser("verify", help="check parquet files against the manifest checksums")
    s = sub.add_parser("serve", help="run the API")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s.add_argument("--dsn", default=os.environ.get("NILEGEO_DSN"), help="serve from PostGIS instead of GeoParquet")
    args = ap.parse_args(argv)
    root = Path(args.data)
    if args.cmd == "build":
        from .pipeline import run
        m = run(root, args.layer, refresh_osm=args.refresh_osm)
        print(f"dataset version {m['version']}")
        for lid, i in m["layers"].items():
            print(f"  {lid:17s} {i['rows']:6d} features  {i['bytes']/1024:8.1f} KiB")
        return 0
    if args.cmd == "verify":
        from .ingest import sha256_file
        m = json.loads((root / "manifest.json").read_text())
        bad = [lid for lid, i in m["layers"].items() if sha256_file(root / i["path"]) != i["sha256"]]
        print("ok" if not bad else f"checksum mismatch: {', '.join(bad)}")
        return 1 if bad else 0
    if args.cmd == "load-postgis":
        from .postgis import load
        if not args.dsn:
            print("--dsn or NILEGEO_DSN required", file=sys.stderr)
            return 2
        res = load(root, args.dsn)
        print(f"loaded dataset {res['dataset_version']}: " + ", ".join(f"{k}={v}" for k, v in res["rows"].items()))
        return 0
    if args.cmd == "diff":
        from .diff import diff_datasets
        d = diff_datasets(Path(args.other), root)
        print(f"{d['old_version']} -> {d['new_version']}")
        for lid, r in d["layers"].items():
            if r["status"] == "unchanged":
                print(f"  {lid:17s} unchanged")
            elif "added" in r:
                print(f"  {lid:17s} +{len(r['added'])} -{len(r['removed'])} props~{len(r['changed_properties'])} geom~{len(r['geometry_changed'])}")
            else:
                print(f"  {lid:17s} {r['status']}")
        return 0
    if args.cmd == "site":
        from .site import build_site
        out = build_site(root, Path(args.out), args.base_url)
        print(f"site written to {out}")
        return 0
    if args.cmd == "serve":
        import uvicorn
        os.environ["NILEGEO_DATA"] = str(root)
        if args.dsn:
            os.environ["NILEGEO_DSN"] = args.dsn
        uvicorn.run("nilegeo.api:app_factory", factory=True, host=args.host, port=args.port)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
