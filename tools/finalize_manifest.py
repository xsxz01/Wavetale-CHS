#!/usr/bin/env python3
"""Refresh dist/manifest.json after post-processing steps (e.g. font patch)."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=r"D:\Workspace\Wavetale_chs\dist\gamefiles")
    ap.add_argument("--manifest", default=r"D:\Workspace\Wavetale_chs\dist\manifest.json")
    ap.add_argument("--version", default=None, help="default: keep existing manifest version")
    ap.add_argument("--appid", default="1823930")
    args = ap.parse_args()

    root = Path(args.dir)
    manifest_path = Path(args.manifest)
    files = []
    for path in sorted(root.iterdir()):
        if not path.is_file():
            continue
        if path.name == manifest_path.name:
            continue
        files.append({"path": path.name, "size": path.stat().st_size, "sha256": sha256(path)})

    old = {}
    if manifest_path.is_file():
        try:
            old = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            old = {}

    manifest = {
        "name": old.get("name", "Wavetale 简体中文汉化"),
        "version": args.version or old.get("version") or "1.0.0",
        "built_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "game_appid": args.appid,
        "files": files,
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = manifest_path.with_suffix(manifest_path.suffix + ".tmp")
    tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(manifest_path)
    print(f"manifest updated: {manifest_path}")
    for f in files:
        print(f"  {f['path']} {f['size']} {f['sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
