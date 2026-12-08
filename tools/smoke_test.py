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


def capture_screen(path: Path, pid: int | None = None) -> None:
    try:
        from PIL import ImageGrab  # type: ignore

        # Try to bring the game window to the foreground and capture just it.
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        found = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def enum_proc(hwnd, lparam):
            length = user32.GetWindowTextLengthW(hwnd)
            if length:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                target_pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(target_pid))
                if (pid is not None and target_pid.value == pid) or (
                    pid is None and "wavetale" in buf.value.lower()
                ):
                    found.append((hwnd, buf.value, target_pid.value))
            return True

        user32.EnumWindows(enum_proc, 0)
        rect = None
        if found:
            hwnd = found[0][0]
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
            r = wintypes.RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(r)):
                rect = (r.left, r.top, r.right, r.bottom)
            print(f"[window] {found[0][1]!r} rect={rect}")
            # PrintWindow works even if the window is not the foreground window.
            try:
                from PIL import Image

                w = r.right - r.left
                h = r.bottom - r.top
                hwnd_dc = user32.GetWindowDC(hwnd)
                mfc_dc = ctypes.windll.gdi32.CreateCompatibleDC(hwnd_dc)
                save_bitmap = ctypes.windll.gdi32.CreateCompatibleBitmap(hwnd_dc, w, h)
                ctypes.windll.gdi32.SelectObject(mfc_dc, save_bitmap)
                ok = user32.PrintWindow(hwnd, mfc_dc, 2)  # PW_RENDERFULLCONTENT
                if ok:
                    class BITMAPINFOHEADER(ctypes.Structure):
                        _fields_ = [
                            ("biSize", wintypes.DWORD),
                            ("biWidth", wintypes.LONG),
                            ("biHeight", wintypes.LONG),
                            ("biPlanes", wintypes.WORD),
                            ("biBitCount", wintypes.WORD),
                            ("biCompression", wintypes.DWORD),
                            ("biSizeImage", wintypes.DWORD),
                            ("biXPelsPerMeter", wintypes.LONG),
                            ("biYPelsPerMeter", wintypes.LONG),
                            ("biClrUsed", wintypes.DWORD),
                            ("biClrImportant", wintypes.DWORD),
                        ]

                    bmi = BITMAPINFOHEADER()
                    bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
                    bmi.biWidth = w
                    bmi.biHeight = -h
                    bmi.biPlanes = 1
                    bmi.biBitCount = 32
                    bmi.biCompression = 0
                    buf = ctypes.create_string_buffer(w * h * 4)
                    got = ctypes.windll.gdi32.GetDIBits(
                        mfc_dc, save_bitmap, 0, h, buf, ctypes.byref(bmi), 0
                    )
                    if got:
                        img = Image.frombuffer(
                            "RGBA", (w, h), buf, "raw", "BGRA", 0, 1
                        )
                        img.save(path)
                        print(f"[screenshot] {path} ({img.width}x{img.height})")
                        ctypes.windll.gdi32.DeleteObject(save_bitmap)
                        ctypes.windll.gdi32.DeleteDC(mfc_dc)
                        user32.ReleaseDC(hwnd, hwnd_dc)
                        return
                ctypes.windll.gdi32.DeleteObject(save_bitmap)
                ctypes.windll.gdi32.DeleteDC(mfc_dc)
                user32.ReleaseDC(hwnd, hwnd_dc)
            except Exception as exc:
                print(f"[printwindow] failed: {exc}")

        if rect and rect[2] > rect[0] and rect[3] > rect[1]:
            img = ImageGrab.grab(bbox=rect, all_screens=True)
        else:
            img = ImageGrab.grab(all_screens=True)
        img.save(path)
        print(f"[screenshot] {path} ({img.width}x{img.height})")
    except Exception as exc:  # pragma: no cover - best effort
        print(f"[screenshot] failed: {exc}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--game", default=r"D:\Program Files (x86)\Steam\steamapps\common\Wavetale")
    ap.add_argument("--src", default=None, help="patched gamefiles directory (default: dist/gamefiles)")
    ap.add_argument("--wait", type=float, default=25.0)
    ap.add_argument("--keep", action="store_true", help="keep patched files / do not restore")
    ap.add_argument("--no-launch", action="store_true")
    args = ap.parse_args()

    game = Path(args.game)
    data_dir = game / "Wavetale_Data"
    if not (game / "Wavetale.exe").exists() or not data_dir.is_dir():
        print(f"[error] not a Wavetale install: {game}")
        return 2

    src_dir = Path(args.src) if args.src else PROJECT / "dist" / "gamefiles"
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
            capture_screen(PROJECT / ".build" / "smoke.png", proc.pid)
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
