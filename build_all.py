#!/usr/bin/env python3
"""One-shot build for the Wavetale Simplified-Chinese mod.

Run from the repository root:
    python build_all.py

The script deliberately keeps the expensive translation step opt-in
(``--translate``) because the machine-translated data is already checked in.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
GAME = Path(r"D:\Program Files (x86)\Steam\steamapps\common\Wavetale")
DIST = ROOT / "dist"
GAMEFILES = DIST / "gamefiles"
DATA = ROOT / "data"


def run(cmd: list[str], **kw) -> None:
    print("\n$", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run(cmd, check=True, cwd=str(ROOT), **kw)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--game", default=str(GAME))
    ap.add_argument("--translate", action="store_true", help="re-run extraction and machine translation")
    ap.add_argument("--skip-installer", action="store_true")
    ap.add_argument("--skip-manager", action="store_true")
    args = ap.parse_args()

    py = sys.executable
    if args.translate:
        run([py, "tools/extract.py", "--game", args.game])
        run([py, "tools/translate.py", "--workers", "6", "--timeout", "20"])

    # 1. Font patch must run first: build_mod consumes the font-enabled
    #    sharedassets0.assets and then adds platform / dialogue paths on top.
    run([py, "tools/font_patch.py", "--game", args.game, "--out", str(GAMEFILES)])

    # 2. Patch resources.assets / globalgamemanagers / level3 and merge the
    #    platform + DialogSettings changes into sharedassets0.assets.
    run(
        [
            py,
            "tools/build_mod.py",
            "--game",
            args.game,
            "--data",
            str(DATA),
            "--out",
            str(GAMEFILES),
            "--manifest",
            str(DIST / "manifest.json"),
            "--version",
            "1.1.0",
        ]
    )

    # 3. Add the new dynamic Chinese font to TMP_Settings' global fallback.
    res_assets = GAMEFILES / "resources.assets"
    run(
        [
            py,
            "-c",
            "import sys; sys.path.insert(0, 'tools'); import font_patch; "
            f"print(font_patch.patch_tmp_settings(r'{res_assets}'))",
        ]
    )

    # 4. Refresh manifest hashes after the TMP_Settings mutation.
    run([py, "tools/finalize_manifest.py", "--dir", str(GAMEFILES), "--manifest", str(DIST / "manifest.json"), "--version", "1.1.0"])

    # 5. Build the single-file windowed installer.
    if not args.skip_installer:
        run(
            [
                "pwsh",
                "-NoProfile",
                "-File",
                str(ROOT / "build_installer.ps1"),
                "-RequireReal",
                "-Rebuild",
            ]
        )

    # 6. Build the single-file mod manager (if present).
    manager_script = ROOT / "build_mod_manager.ps1"
    if not args.skip_manager and manager_script.exists():
        run(["pwsh", "-NoProfile", "-File", str(manager_script)])

    print("\nDone.")
    print(f"  installer: {DIST / 'Wavetale_CHS_Setup.exe'}")
    print(f"  manager:   {DIST / 'Wavetale_Mod_Manager.exe'}")
    print(f"  payload:   {DIST / 'payload.zip'}")
    print(f"  editor:    {ROOT / 'editor' / 'translator_editor.py'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
