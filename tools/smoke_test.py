"""Wavetale CHS mod smoke test.

Backs up the patched asset files, copies dist/gamefiles over the game,
launches the game, captures a screenshot and the Player.log, then restores
the original files no matter what.

Usage:
    python tools/smoke_test.py --game "D:\\...\\Wavetale" --wait 25
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ASSETS = ["resources.assets", "globalgamemanagers", "level3", "sharedassets0.assets"]
PROJECT = Path(__file__).resolve().parent.parent


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def player_log_path() -> Path:
    return Path(os.environ["USERPROFILE"]) / "AppData/LocalLow/Thunderful/Wavetale/Player.log"


def capture_screen(path: Path) -> None:
    try:
        from PIL import ImageGrab  # type: ignore

        img = ImageGrab.grab()
        img.save(path)
        print(f"[screenshot] {path} ({img.width}x{img.height})")
    except Exception as exc:  # pragma: no cover - best effort
        print(f"[screenshot] failed: {exc}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--game", default=r"D:\Program Files (x86)\Steam\steamapps\common\Wavetale")
    ap.add_argument("--wait", type=float, default=25.0)
    ap.add_argument("--keep", action="store_true", help="keep patched files / do not restore")
    ap.add_argument("--no-launch", action="store_true")
    args = ap.parse_args()

    game = Path(args.game)
    data_dir = game / "Wavetale_Data"
    if not (game / "Wavetale.exe").exists() or not data_dir.is_dir():
        print(f"[error] not a Wavetale install: {game}")
        return 2

    src_dir = PROJECT / "dist" / "gamefiles"
    if not src_dir.is_dir():
        print(f"[error] missing {src_dir}; run the patcher first")
        return 2

    backup_dir = PROJECT / ".build" / "smoke_backup"
    backup_dir.mkdir(parents=True, exist_ok=True)
    log_path = player_log_path()
    log_backup = PROJECT / ".build" / "Player.before.log"

    copied: list[tuple[Path, Path, str, str]] = []
    try:
        for name in ASSETS:
            src = src_dir / name
            if not src.exists():
                print(f"[skip] {name} not in dist/gamefiles")
                continue
            dst = data_dir / name
            backup = backup_dir / name
            if not backup.exists():
                print(f"[backup] {dst} -> {backup}")
                shutil.copy2(dst, backup)
            orig_hash = sha256(dst)
            copied.append((src, dst, orig_hash, sha256(src)))
            print(f"[patch] {src} -> {dst}")
            shutil.copy2(src, dst)

        if log_path.exists():
            shutil.copy2(log_path, log_backup)
            log_path.unlink()

        if not args.no_launch:
            print(f"[launch] {game / 'Wavetale.exe'}")
            proc = subprocess.Popen([str(game / "Wavetale.exe")], cwd=str(game))
            deadline = time.time() + args.wait
            while time.time() < deadline and proc.poll() is None:
                time.sleep(0.5)
            capture_screen(PROJECT / ".build" / "smoke.png")
            time.sleep(2)
            if proc.poll() is None:
                print("[launch] terminating")
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    capture_output=True,
                )
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    pass
            print(f"[launch] exit code: {proc.poll()}")

        if log_path.exists():
            text = log_path.read_text(encoding="utf-8", errors="replace")
            out = PROJECT / ".build" / "smoke_player.log"
            shutil.copy2(log_path, out)
            print(f"[log] saved {out} ({len(text)} chars)")
            keys = ("LOCALIZATION", "Chinese", "zhHans", "glyph", "font", "Font", "Exception", "ERROR", "error")
            for i, line in enumerate(text.splitlines(), 1):
                if any(k in line for k in keys):
                    print(f"[log:{i}] {line}")
        else:
            print("[log] Player.log not created")
    finally:
        if not args.keep:
            for _src, dst, orig_hash, _new_hash in copied:
                backup = backup_dir / dst.name
                if backup.exists():
                    shutil.copy2(backup, dst)
                    ok = sha256(dst) == orig_hash
                    print(f"[restore] {dst} {'ok' if ok else 'HASH MISMATCH'}")
            if log_backup.exists():
                # leave the smoke-test log in place; do not overwrite user's old log
                pass
        else:
            print("[keep] patched files left in place")

    return 0


if __name__ == "__main__":
    sys.exit(main())
