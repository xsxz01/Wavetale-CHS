"""把 dist/gamefiles + dist/manifest.json 打包成单文件 payload（zip）。

用法：
  真实数据：python installer/make_payload.py --gamefiles dist/gamefiles \
                --manifest dist/manifest.json --out dist/payload.zip
  测试数据：python installer/make_payload.py --test --out .build/installer_test/payload.zip

payload.zip 结构（根目录扁平）：
  manifest.json
  resources.assets
  globalgamemanagers
  level3
  sharedassets0.assets

脚本会校验 manifest 中每个文件的 SHA256，校验失败直接退出，避免产出坏 payload。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
import zipfile
from pathlib import Path

PAYLOAD_FILES = (
    "resources.assets",
    "globalgamemanagers",
    "level3",
    "sharedassets0.assets",
)
FIXED_DATE = (2026, 1, 1, 0, 0, 0)

TEST_SIZES = {
    "resources.assets": 24 * 1024,
    "globalgamemanagers": 8 * 1024,
    "level3": 12 * 1024,
    "sharedassets0.assets": 6 * 1024,
}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            block = f.read(chunk_size)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def human_size(num: int) -> str:
    value = float(num)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} GB"


def _write_member(zf: zipfile.ZipFile, name: str, data: bytes | None = None,
                  source: Path | None = None) -> None:
    info = zipfile.ZipInfo(name, date_time=FIXED_DATE)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    with zf.open(info, "w") as dst:
        if data is not None:
            dst.write(data)
        elif source is not None:
            with open(source, "rb") as src:
                shutil.copyfileobj(src, dst, 1024 * 1024)
        else:  # pragma: no cover - 调用方保证二者之一
            raise ValueError("data 与 source 不能同时为空")


def _manifest_bytes(manifest: dict) -> bytes:
    return (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def build_test_payload(out_path: Path, version: str = "0.0.0-test") -> dict:
    now = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    files = []
    contents: dict[str, bytes] = {}
    for name, size in TEST_SIZES.items():
        seed = hashlib.sha256(name.encode("utf-8")).digest()
        blob = bytearray()
        counter = 0
        while len(blob) < size:
            blob.extend(hashlib.sha256(seed + counter.to_bytes(4, "little")).digest())
            counter += 1
        data = bytes(blob[:size])
        contents[name] = data
        files.append({"path": name, "sha256": sha256_bytes(data)})

    manifest = {
        "name": "Wavetale 简体中文汉化（测试数据）",
        "version": version,
        "built_at": now,
        "game_appid": "1823930",
        "files": files,
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(out_path.name + ".building")
    with zipfile.ZipFile(tmp, "w") as zf:
        _write_member(zf, "manifest.json", data=_manifest_bytes(manifest))
        for rec in files:
            _write_member(zf, rec["path"], data=contents[rec["path"]])
    os.replace(tmp, out_path)
    return manifest


def build_real_payload(gamefiles: Path, manifest_path: Path, out_path: Path) -> dict:
    if not manifest_path.is_file():
        raise SystemExit(f"[错误] 找不到 {manifest_path}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except ValueError as exc:
        raise SystemExit(f"[错误] manifest.json 解析失败：{exc}")

    if not isinstance(manifest, dict):
        raise SystemExit("[错误] manifest.json 应为 JSON 对象")
    version = str(manifest.get("version") or "").strip()
    if not version:
        raise SystemExit("[错误] manifest.json 缺少 version")
    app_id = str(manifest.get("game_appid") or "").strip()
    if app_id and app_id != "1823930":
        raise SystemExit(f"[错误] manifest game_appid={app_id}，期望 1823930")

    raw_files = manifest.get("files")
    if not isinstance(raw_files, list) or not raw_files:
        raise SystemExit("[错误] manifest.json 中 files 为空，请先运行打包器 tools/build_mod.py")

    available: dict[str, Path] = {}
    for child in gamefiles.rglob("*"):
        if child.is_file():
            if child.name in available:
                raise SystemExit(f"[错误] dist/gamefiles 中存在重名文件：{child.name}")
            available[child.name] = child

    entries: list[tuple[str, Path, str]] = []
    for item in raw_files:
        if not isinstance(item, dict):
            raise SystemExit(f"[错误] manifest 文件条目无效：{item!r}")
        name = str(item.get("path") or "").replace("\\", "/").rsplit("/", 1)[-1]
        expected = str(item.get("sha256") or "").strip().lower()
        if not name:
            raise SystemExit(f"[错误] manifest 文件条目缺少 path：{item!r}")
        if name not in PAYLOAD_FILES:
            print(f"[跳过] manifest 中的未知文件：{name}")
            continue
        if name not in available:
            raise SystemExit(f"[错误] dist/gamefiles 中缺少 {name}，请先重新打包")
        actual = sha256_file(available[name])
        if actual != expected:
            raise SystemExit(
                f"[错误] {name} SHA256 与 manifest 不一致：\n"
                f"        manifest: {expected}\n"
                f"        实际文件: {actual}\n"
                "        请重新运行 tools/build_mod.py 生成 dist/manifest.json"
            )
        entries.append((name, available[name], expected))

    if not entries:
        raise SystemExit("[错误] manifest 中没有可打包的文件")

    order = {name: i for i, name in enumerate(PAYLOAD_FILES)}
    entries.sort(key=lambda item: order[item[0]])

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(out_path.name + ".building")
    try:
        with zipfile.ZipFile(tmp, "w", allowZip64=True) as zf:
            _write_member(zf, "manifest.json", data=_manifest_bytes(manifest))
            for name, source, _digest in entries:
                print(f"[打包] {name}  {human_size(source.stat().st_size)}")
                _write_member(zf, name, source=source)
        os.replace(tmp, out_path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)

    # 写完后回读校验
    with zipfile.ZipFile(out_path) as zf:
        names = {info.filename for info in zf.infolist()}
        if "manifest.json" not in names:
            raise SystemExit("[错误] payload 写入后缺少 manifest.json")
        for name, _source, expected in entries:
            if name not in names:
                raise SystemExit(f"[错误] payload 写入后缺少 {name}")
            digest = hashlib.sha256()
            with zf.open(name) as f:
                while True:
                    block = f.read(1024 * 1024)
                    if not block:
                        break
                    digest.update(block)
            if digest.hexdigest() != expected:
                raise SystemExit(f"[错误] payload 回读校验失败：{name}")
    return manifest


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    parser = argparse.ArgumentParser(description="构建 Wavetale CHS payload.zip")
    parser.add_argument("--test", action="store_true", help="生成小型测试 payload")
    parser.add_argument("--gamefiles", default="dist/gamefiles")
    parser.add_argument("--manifest", default="dist/manifest.json")
    parser.add_argument("--out", default="dist/payload.zip")
    args = parser.parse_args(argv)

    out_path = Path(args.out).expanduser()
    if args.test:
        manifest = build_test_payload(out_path)
        print(f"[测试 payload] 版本 {manifest['version']}，文件 {len(manifest['files'])} 个")
    else:
        manifest = build_real_payload(
            Path(args.gamefiles).expanduser(),
            Path(args.manifest).expanduser(),
            out_path,
        )
        print(f"[真实 payload] {manifest.get('name', '')} v{manifest.get('version')}")

    size = out_path.stat().st_size
    print(f"[完成] {out_path}  {human_size(size)}  SHA256 {sha256_file(out_path)}")
    print(f"[信息] 共 {len(manifest['files'])} 个文件："
          + ", ".join(item["path"] for item in manifest["files"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
