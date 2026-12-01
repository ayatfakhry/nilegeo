"""Compare two built datasets feature by feature (added, removed, changed properties, moved geometry)."""
from __future__ import annotations

import json
from pathlib import Path

import pyarrow.parquet as pq


def _load(root: Path, layer: str, info: dict) -> dict[str, tuple[dict, bytes]]:
    t = pq.read_table(Path(root) / info["path"]).to_pylist()
    return {r["id"]: ({k: v for k, v in r.items() if k not in ("id", "bbox", "geometry")}, r["geometry"]) for r in t}


def diff_datasets(old_root: Path, new_root: Path) -> dict:
    old = json.loads((Path(old_root) / "manifest.json").read_text())
    new = json.loads((Path(new_root) / "manifest.json").read_text())
    out = {"old_version": old["version"], "new_version": new["version"], "layers": {}}
    for lid in sorted(set(old["layers"]) | set(new["layers"])):
        if lid not in old["layers"] or lid not in new["layers"]:
            out["layers"][lid] = {"status": "added" if lid in new["layers"] else "removed"}
            continue
        a, b = _load(old_root, lid, old["layers"][lid]), _load(new_root, lid, new["layers"][lid])
        added, removed = sorted(set(b) - set(a)), sorted(set(a) - set(b))
        changed = sorted(i for i in set(a) & set(b) if a[i][0] != b[i][0])
        moved = sorted(i for i in set(a) & set(b) if a[i][1] != b[i][1])
        out["layers"][lid] = {"status": "unchanged" if not (added or removed or changed or moved) else "changed",
                              "added": added, "removed": removed, "changed_properties": changed, "geometry_changed": moved}
    return out
