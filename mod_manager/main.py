"""Wavetale Mod 管理器 —— 程序入口。

用法：
  python mod_manager/main.py                    # 开发模式窗口
  python mod_manager/main.py --selftest out.json
  Wavetale_Mod_Manager.exe                      # 发布版窗口
  Wavetale_Mod_Manager.exe --selftest out.json  # 无窗口自检
  Wavetale_Mod_Manager.exe --screenshot docs/assets
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path

import mm_core as core


def _write_json(path: str, data: dict) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    if path in ("-", ""):
        try:
            print(text)
        except Exception:  # noqa: BLE001
            pass
        return
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def run_selftest(payload_path: Path | None, out_path: str) -> int:
    import mm_selftest

    if payload_path is None:
        result = {
            "ok": False,
            "error": "未找到内置 payload.zip",
            "frozen": bool(getattr(sys, "frozen", False)),
            "argv": sys.argv,
        }
    else:
        try:
            result = mm_selftest.run_self_test(payload_path, log=None)
        except Exception as exc:  # noqa: BLE001
            result = {
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc(),
            }
    result["frozen"] = bool(getattr(sys, "frozen", False))
    result["executable"] = sys.executable
    result["payload_resolved"] = str(payload_path) if payload_path else None
    result["app_version"] = core.APP_VERSION
    _write_json(out_path, result)
    return 0 if result.get("ok") else 1


def _screenshot_game_dir(game_override: str | None) -> str:
    config = core.load_config()
    candidates = [game_override or "", config.game_dir]
    for candidate in candidates:
        ok, _ = core.try_validate_game_dir(candidate)
        if ok:
            return str(candidate)
    detected = core.detect_game_dir()
    return str(detected) if detected is not None else (game_override or config.game_dir or "")


def render_screenshots(out_dir: Path, payload_path: Path | None,
                       game_override: str | None = None) -> list[Path]:
    import mm_render as ui

    game_dir = _screenshot_game_dir(game_override)
    dashboard = core.load_dashboard(game_dir, payload_path)
    config = core.load_config()
    view = ui.View(
        game=dashboard.game,
        payload_ready=dashboard.payload_ready,
        payload_version=(dashboard.builtin.version if dashboard.builtin else ""),
        payload_error=dashboard.payload_error,
        mods=dashboard.mods,
        active_key=dashboard.active_key,
        backups=dashboard.backups,
        keep_backup=config.keep_backup,
        launch_args=config.launch_args,
        mods_dir=str(core.managed_mods_dir()),
        log_path=str(core.log_path()),
        app_version=core.APP_VERSION,
        scale=1.0,
    )
    paths: list[Path] = []
    for page in ("main", "mods", "backups", "settings"):
        view.page = page
        view.hover = None
        view.modal = None
        view.status = ""
        target = Path(out_dir) / f"manager-{page}.png"
        ui.save_png(view, target)
        paths.append(target)
    return paths


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=f"{core.APP_NAME} {core.APP_VERSION}", add_help=True)
    parser.add_argument("--selftest", nargs="?", const="-", default=None,
                        help="运行自检并写出 JSON（不打开窗口）")
    parser.add_argument("--screenshot", default=None, metavar="DIR",
                        help="离屏渲染四个页面到 DIR/manager-*.png")
    parser.add_argument("--payload", default=None, help="指定 payload.zip 或目录")
    parser.add_argument("--game", default=None, help="指定 Wavetale 游戏目录")
    parser.add_argument("--page", default="main",
                        choices=("main", "mods", "backups", "settings"),
                        help="启动时显示的页面")
    parser.add_argument("--scale", type=float, default=None,
                        help="界面缩放（默认按 DPI 自动计算）")
    parser.add_argument("--version", action="store_true", help="显示版本后退出")
    args = parser.parse_args(argv)

    if args.version:
        print(f"{core.APP_NAME} {core.APP_VERSION}")
        return 0

    payload_path = core.resolve_payload(args.payload)

    if args.selftest is not None:
        return run_selftest(payload_path, args.selftest)

    if args.screenshot:
        try:
            paths = render_screenshots(Path(args.screenshot), payload_path,
                                       args.game)
        except Exception as exc:  # noqa: BLE001
            print(f"screenshot failed: {exc}", file=sys.stderr)
            traceback.print_exc()
            return 1
        for path in paths:
            print(path)
        return 0

    import mm_ui
    return mm_ui.run_gui(payload_path, game_override=args.game,
                         initial_page=args.page, scale=args.scale)


if __name__ == "__main__":
    raise SystemExit(main())
