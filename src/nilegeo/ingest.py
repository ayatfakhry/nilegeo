"""Fetch pinned source files and verify them against a checksum lock file."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import httpx

from .config import Layer


class ChecksumMismatch(RuntimeError):
    pass


def content_sha256(path: Path) -> str:
    """Hash of what a GeoParquet file contains (column names and every value, geometry as WKB),
    independent of how a given pyarrow version lays out the file bytes."""
    import pyarrow.parquet as pq

    table = pq.read_table(path)
    h = hashlib.sha256()
    for name in table.column_names:
        h.update(name.encode() + b"\0")
        for value in table.column(name).to_pylist():
            h.update(repr(value).encode() + b"\1")
    return h.hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_lock(lock_path: Path) -> dict:
    return json.loads(lock_path.read_text()) if lock_path.exists() else {}


def fetch_layer(layer: Layer, raw_dir: Path, lock_path: Path, client: httpx.Client | None = None) -> Path:
    """Download a layer if missing. First run records its sha256 in the lock file;
    later runs fail loudly if the bytes differ."""
    raw_dir.mkdir(parents=True, exist_ok=True)
    dest = raw_dir / layer.source_file
    if not dest.exists():
        own = client is None
        client = client or httpx.Client(timeout=120, follow_redirects=True)
        try:
            with client.stream("GET", layer.url) as r:
                r.raise_for_status()
                tmp = dest.with_suffix(dest.suffix + ".part")
                with open(tmp, "wb") as f:
                    for chunk in r.iter_bytes():
                        f.write(chunk)
                tmp.replace(dest)
        finally:
            if own:
                client.close()
    digest = sha256_file(dest)
    lock = load_lock(lock_path)
    entry = lock.get(layer.id)
    if entry is None:
        lock[layer.id] = {"url": layer.url, "sha256": digest, "bytes": dest.stat().st_size}
        lock_path.write_text(json.dumps(lock, indent=2, sort_keys=True) + "\n")
    elif entry["sha256"] != digest:
        raise ChecksumMismatch(f"{layer.id}: expected {entry['sha256'][:12]}, got {digest[:12]}")
    return dest
