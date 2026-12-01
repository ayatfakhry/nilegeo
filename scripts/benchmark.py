"""Latency of common queries on both backends (in-process, no network). Usage:
    python scripts/benchmark.py --data data --dsn postgresql://...   (--dsn optional)"""
import argparse
import statistics
import time

from fastapi.testclient import TestClient

from nilegeo.api import create_app

QUERIES = [
    ("items, bbox around Cairo (places)", "/v1/collections/populated_places/items", {"bbox": "30.8,29.8,31.8,30.4"}),
    ("items, bbox Nile Delta (admin1 polygons)", "/v1/collections/admin1/items", {"bbox": "30,30,32,31.5"}),
    ("items, name search 'nile' (rivers)", "/v1/collections/rivers/items", {"q": "nile"}),
    ("near Cairo, 20 km (hospitals)", "/v1/near", {"lon": 31.2357, "lat": 30.0444, "collection": "hospitals", "radius_km": 20}),
    ("single feature by id", "/v1/collections/populated_places/items/1159141391", {}),
]


def bench(client, path, params, n=60):
    client.get(path, params=params)  # warm up
    ts = []
    for _ in range(n):
        t = time.perf_counter()
        client.get(path, params=params)
        ts.append((time.perf_counter() - t) * 1000)
    ts.sort()
    return statistics.median(ts), ts[int(0.95 * len(ts)) - 1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data")
    ap.add_argument("--dsn")
    a = ap.parse_args()
    backends = {"DuckDB": TestClient(create_app(a.data))}
    if a.dsn:
        backends["PostGIS"] = TestClient(create_app(a.data, dsn=a.dsn))
    print("| Query | " + " | ".join(f"{b} p50 / p95 (ms)" for b in backends) + " |")
    print("|---|" + "---|" * len(backends))
    for name, path, params in QUERIES:
        cells = []
        for c in backends.values():
            p50, p95 = bench(c, path, params)
            cells.append(f"{p50:.1f} / {p95:.1f}")
        print(f"| {name} | " + " | ".join(cells) + " |")


if __name__ == "__main__":
    main()
