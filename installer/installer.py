"""Wavetale 简体中文汉化安装器 —— 单文件窗口程序入口。

游戏菜单风格的四页向导：
  1. 欢迎 / 选择游戏目录
  2. 确认安装
  3. 安装进度（独立页面，不混入其它功能）
  4. 完成
另有独立的「维护 / 恢复原版」页面。

用法：
  python installer/installer.py                  # 开发模式 GUI
  python installer/installer.py --selftest out.json
  Wavetale_CHS_Setup.exe                         # 发布版 GUI
  Wavetale_CHS_Setup.exe --selftest out.json     # 发布版自检（无窗口）
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import sys
import tempfile
import threading
import traceback
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox

import install_core as core
import selftest
import theme

APP_TITLE = "Wavetale 简体中文汉化"
APP_VERSION = "1.1.0"


# --------------------------------------------------------------------------
# payload 定位
# --------------------------------------------------------------------------

def _is_payload(path: Path) -> bool:
    if path.is_dir():
        return (path / "manifest.json").is_file()
    return path.is_file() and path.suffix.lower() == ".zip"


def resolve_payload(explicit: str | None = None) -> Path | None:
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get("WAVETALE_CHS_PAYLOAD")
    if env:
        candidates.append(Path(env).expanduser())

    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        base = Path(meipass)
        # --add-data "payload.zip;payload" -> <MEIPASS>/payload/payload.zip
        candidates.extend([
            base / "payload" / "payload.zip",
            base / "payload.zip",
            base / "payload",
        ])

    here = Path(__file__).resolve().parent
    repo = here.parent
    candidates.extend([
        repo / "dist" / "payload.zip",
        repo / ".build" / "installer_test" / "payload.zip",
        here / "payload.zip",
    ])

    for candidate in candidates:
        try:
            if _is_payload(candidate):
                return candidate
        except OSError:
            continue
    return None


def _pretty_backup_path(game, raw) -> str:
    """把备份绝对路径显示成相对于游戏目录的形式，避免长路径折行。"""
    if not raw:
        return "（无）"
    try:
        path = Path(str(raw))
        if game is not None:
            return str(path.resolve().relative_to(Path(game).resolve()))
    except (OSError, ValueError):
        pass
    return str(raw)


# --------------------------------------------------------------------------
# 图形界面
# --------------------------------------------------------------------------

class InstallerApp:
    """四页向导 + 独立维护页。只负责界面与线程调度，文件操作全在 install_core。"""

    def __init__(self, root: tk.Tk, payload_path: Path):
        self.root = root
        self.payload_path = payload_path
        self.payload: core.Payload | None = None
        self.payload_note = "正在加载安装数据 ..."
        self.queue: queue.Queue = queue.Queue()
        self.busy = False
        self.current_action = ""
        self.install_result: dict = {}
        self._retry_force = None
        self._log_tail: list[str] = []
        self._page_name = ""
        self._progress_title = "正在安装"
        self._bg_job = None
        self._bg_size = (0, 0)

        self.path_var = tk.StringVar()
        self.keep_backup_var = tk.BooleanVar(value=True)

        self.scale = self._compute_scale()
        try:
            self.root.tk.call("tk", "scaling", 96.0 * self.scale / 72.0)
        except tk.TclError:
            pass
        theme.init(self.root, self.scale)

        self._build_shell()
        self._load_payload()
        self._auto_detect(silent=True)
        preset = os.environ.get("WAVETALE_CHS_GAME_DIR")
        if preset and core.try_validate_game_dir(preset)[0]:
            self.path_var.set(str(Path(preset)))
        self.show_page("welcome")
        self.root.after(80, self._poll_queue)

    # -- 尺寸 / 外壳 ---------------------------------------------------
    def _compute_scale(self) -> float:
        try:
            dpi = float(self.root.winfo_fpixels("1i")) / 96.0
        except tk.TclError:
            dpi = 1.0
        screen_w = max(self.root.winfo_screenwidth(), 800)
        screen_h = max(self.root.winfo_screenheight(), 600)
        fit = min(screen_w / 1200.0, screen_h / 820.0)
        return max(0.82, min(dpi, fit, 1.55))

    @property
    def window_size(self) -> tuple[int, int]:
        return int(round(1100 * self.scale)), int(round(700 * self.scale))

    def _build_shell(self) -> None:
        self.root.title(f"{APP_TITLE} v{APP_VERSION}")
        self.canvas = tk.Canvas(
            self.root, bg=theme.SKY_STOPS[0][1], highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self._on_canvas_configure)

        # 深色半透明面板：贴右侧，左侧露出天空 / 落日，贴近游戏主菜单
        self.panel = tk.Frame(
            self.canvas, bg=theme.PANEL,
            highlightthickness=1, highlightbackground=theme.PANEL_EDGE)
        self.panel.place(relx=1.0, rely=0.545, anchor="e",
                         relwidth=0.665, relheight=0.84)
        self.panel.columnconfigure(0, weight=1)
        self.panel.rowconfigure(0, weight=1)

        self.page_host = tk.Frame(self.panel, bg=theme.PANEL)
        self.page_host.grid(row=0, column=0, sticky="nsew")

        footer = tk.Frame(self.panel, bg=theme.PANEL)
        footer.grid(row=1, column=0, sticky="ew",
                    padx=theme.px(52), pady=(0, theme.px(14)))
        tk.Frame(footer, bg=theme.PANEL_EDGE, height=1).pack(fill="x", pady=(0, theme.px(8)))
        row = tk.Frame(footer, bg=theme.PANEL)
        row.pack(fill="x")
        theme.make_label(row, "Wavetale 简体中文汉化 · 安装向导",
                         size=8, fg=theme.TEXT_MUTED).pack(side="left")
        theme.make_label(row, f"v{APP_VERSION}", size=8,
                         fg=theme.TEXT_MUTED).pack(side="right")

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.bind("<Escape>", self._on_escape)

    def _on_canvas_configure(self, event) -> None:
        if (abs(event.width - self._bg_size[0]) < 4
                and abs(event.height - self._bg_size[1]) < 4):
            return
        if self._bg_job is not None:
            try:
                self.root.after_cancel(self._bg_job)
            except tk.TclError:
                pass
        self._bg_job = self.root.after(40, self._redraw_background)

    def _redraw_background(self) -> None:
        self._bg_job = None
        width = self.canvas.winfo_width()
        height = self.canvas.winfo_height()
        if width < 8 or height < 8:
            return
        self._bg_size = (width, height)
        theme.draw_background(self.canvas, width, height)
        # 面板是 canvas 的子控件，始终绘制在背景之上；这里只保证层级顺序
        self.panel.lift()

    # -- 安装数据 / 路径状态 --------------------------------------------
    def _load_payload(self) -> None:
        try:
            self.payload = core.load_payload(self.payload_path)
        except Exception as exc:  # noqa: BLE001
            self.payload = None
            self.payload_note = f"安装数据加载失败：{exc}"
            return
        parts = [f"安装包 v{self.payload.version}",
                 f"{len(self.payload.files)} 个文件"]
        if self.payload.built_at:
            parts.append(f"构建于 {self.payload.built_at[:10]}")
        if getattr(sys, "frozen", False):
            parts.append("单文件版")
        self.payload_note = " · ".join(parts)

    def _valid_game_dir(self) -> Path | None:
        raw = self.path_var.get().strip()
        if not raw:
            return None
        ok, _message = core.try_validate_game_dir(raw)
        return Path(raw).resolve() if ok else None

    def _auto_detect(self, silent: bool = False) -> None:
        try:
            found = core.detect_game_dir()
        except Exception:  # noqa: BLE001 - 检测失败不应中断界面
            found = None
        if found is not None:
            self.path_var.set(str(found))
            self._refresh_path_ui()
            return
        self._refresh_path_ui()
        if not silent and not self.busy:
            messagebox.showwarning(
                "自动检测",
                "未能自动检测到 Wavetale。\n\n"
                "请点击“浏览 ...”手动选择游戏根目录（包含 Wavetale.exe 的目录）。",
            )

    def _browse(self) -> None:
        initial = self.path_var.get().strip() or str(Path.home())
        chosen = filedialog.askdirectory(
            title="选择 Wavetale 游戏目录", initialdir=initial, parent=self.root)
        if not chosen:
            return
        self.path_var.set(str(Path(chosen)))
        ok, message = core.try_validate_game_dir(chosen)
        if not ok:
            messagebox.showerror("目录无效", message)
        self._refresh_path_ui()

    def _refresh_path_ui(self) -> None:
        game = self._valid_game_dir()
        if not self.path_var.get().strip():
            text, color = "尚未选择游戏目录", theme.TEXT_MUTED
        elif game is None:
            _ok, message = core.try_validate_game_dir(self.path_var.get().strip())
            text, color = f"×  {message}", theme.ERROR
        else:
            record = core.read_install_record(game)
            if record:
                text = f"√  已识别游戏目录 · 已安装汉化 v{record.get('version', '未知')}"
            else:
                text = "√  已识别游戏目录 · 当前为原版"
            color = theme.OK

        if getattr(self, "path_status", None) is not None:
            self.path_status.configure(text=text, fg=color)
        if getattr(self, "start_btn", None) is not None:
            enabled = game is not None and self.payload is not None
            self.start_btn.set_enabled(enabled)
            if game is not None and core.is_installed(game):
                self.start_btn.set_text("重新安装")
            else:
                self.start_btn.set_text("开始安装")

    # -- 页面框架 -------------------------------------------------------
    def _new_page(self, title: str | None):
        for child in self.page_host.winfo_children():
            child.destroy()
        self.path_status = None
        self.start_btn = None
        self._log_text = None
        self._progress_bar = None
        self._progress_pct = None
        self._step_label = None

        page = tk.Frame(self.page_host, bg=theme.PANEL)
        page.pack(fill="both", expand=True,
                  padx=theme.px(52), pady=(theme.px(30), theme.px(10)))
        body = tk.Frame(page, bg=theme.PANEL)
        actions = tk.Frame(page, bg=theme.PANEL)

        if title:
            head = tk.Frame(page, bg=theme.PANEL)
            head.pack(fill="x")
            theme.make_label(head, title, size=23, weight="bold").pack()
            theme.divider(head, 210).pack(pady=(theme.px(9), 0))
            body.pack(fill="both", expand=True, pady=(theme.px(16), 0))
            actions.pack(fill="x", pady=(theme.px(6), 0))
        else:
            body.pack(fill="both", expand=True)
            actions.pack(fill="x", pady=(theme.px(4), 0))
        return page, body, actions

    def show_page(self, name: str) -> None:
        self._page_name = name
        if name == "welcome":
            self._page_welcome()
        elif name == "confirm":
            self._page_confirm()
        elif name == "progress":
            self._page_progress(self._progress_title)
        elif name == "done":
            self._page_done()
        elif name == "maintain":
            self._page_maintain()

    # -- 第 1 页：欢迎 / 选择游戏 --------------------------------------
    def _page_welcome(self) -> None:
        _page, body, actions = self._new_page(None)

        brand = tk.Frame(body, bg=theme.PANEL)
        brand.pack(pady=(theme.px(2), 0))
        theme.make_label(brand, "Wavetale", size=46, serif=True,
                         weight="bold").pack()
        theme.make_label(brand, "简体中文汉化", size=18).pack(pady=(theme.px(2), 0))
        theme.divider(brand, 300).pack(pady=(theme.px(14), theme.px(12)))
        theme.make_label(
            brand, "为 Steam 正版《Wavetale》加入中文文本与语言菜单",
            size=10, fg=theme.TEXT_DIM).pack()

        path_box = tk.Frame(body, bg=theme.PANEL)
        path_box.pack(fill="x", pady=(theme.px(24), 0))
        theme.make_label(path_box, "游 戏 目 录", size=9,
                         fg=theme.TEXT_MUTED).pack()

        row = tk.Frame(path_box, bg=theme.PANEL)
        row.pack(fill="x", pady=(theme.px(6), 0))
        entry_wrap = tk.Frame(
            row, bg=theme.PANEL_DEEP,
            highlightthickness=1, highlightbackground=theme.PANEL_EDGE)
        entry_wrap.pack(side="left", fill="x", expand=True)
        self.path_entry = theme.make_entry(entry_wrap, self.path_var, width=40)
        self.path_entry.pack(fill="x", padx=theme.px(10), pady=theme.px(6))
        theme.solid_button(row, "自动检测", self._auto_detect, size=9).pack(
            side="left", padx=(theme.px(8), 0))
        theme.solid_button(row, "浏览 ...", self._browse, size=9).pack(
            side="left", padx=(theme.px(6), 0))
        self.path_entry.bind("<FocusOut>", lambda _e: self._refresh_path_ui())
        self.path_entry.bind("<Return>", lambda _e: self._refresh_path_ui())
        self.path_entry.bind("<KeyRelease>", lambda _e: self._refresh_path_ui())

        self.path_status = theme.make_label(path_box, "", size=9)
        self.path_status.pack(pady=(theme.px(7), 0))
        theme.make_label(path_box, self.payload_note, size=8,
                         fg=theme.TEXT_MUTED).pack(pady=(theme.px(2), 0))

        self.start_btn = theme.MenuButton(
            actions, "开始安装", self._go_confirm,
            size=19, width=360, height=54, bold=True)
        self.start_btn.pack(pady=(theme.px(2), 0))
        theme.MenuButton(
            actions, "维护 / 恢复原版", self._go_maintain,
            size=14, width=360, height=42).pack(pady=(theme.px(2), 0))
        theme.MenuButton(
            actions, "退出", self._on_close,
            size=14, width=360, height=42).pack(pady=(theme.px(2), 0))

        self._refresh_path_ui()
        self.path_entry.focus_set()
        self.root.after_idle(self._path_entry_show_tail)

    def _path_entry_show_tail(self) -> None:
        entry = getattr(self, "path_entry", None)
        if entry is None:
            return
        try:
            entry.icursor("end")
            entry.selection_clear()
            entry.xview_moveto(1.0)
        except tk.TclError:
            pass

    # -- 第 2 页：确认安装 ---------------------------------------------
    def _page_confirm(self) -> None:
        _page, body, actions = self._new_page("确认安装")
        game = self._valid_game_dir()
        if game is None or self.payload is None:
            theme.make_label(body, "请先在首页选择有效的游戏目录。", size=11,
                             fg=theme.WARN).pack(pady=theme.px(24))
            theme.MenuButton(actions, "返回", self._go_welcome,
                             size=14, width=300, height=40).pack()
            return

        payload = self.payload
        record = core.read_install_record(game)

        mid = tk.Frame(body, bg=theme.PANEL)
        mid.pack(expand=True)

        info = tk.Frame(mid, bg=theme.PANEL)
        info.pack()
        info.columnconfigure(1, weight=1)

        def add_row(index: int, label: str, value: str,
                    color: str | None = None, size: float = 10) -> None:
            theme.make_label(info, label, size=9, fg=theme.TEXT_MUTED).grid(
                row=index, column=0, sticky="ne",
                padx=(0, theme.px(18)), pady=theme.px(5))
            theme.make_label(info, value, size=size, fg=color, justify="left",
                             anchor="w", wraplength=theme.px(470)).grid(
                row=index, column=1, sticky="w", pady=theme.px(5))

        add_row(0, "游戏目录", str(game))
        add_row(1, "汉化版本", f"v{payload.version}")
        add_row(2, "安装文件", f"{len(payload.files)} 个\n"
                + "、".join(payload.file_names()))
        add_row(3, "备份位置", "Wavetale_Data\\.chs_backup\\<时间戳>\\")

        if record:
            warn = tk.Frame(mid, bg=theme.PANEL)
            warn.pack(fill="x", pady=(theme.px(12), 0))
            theme.make_label(
                warn,
                f"已检测到汉化 v{record.get('version', '未知')}，安装前会先恢复原版文件，再安装新版本。",
                size=9, fg=theme.WARN, justify="left",
                wraplength=theme.px(560)).pack(anchor="center")

        theme.make_label(
            mid,
            "安装前会自动备份将被覆盖的原文件；任一步失败都会自动回滚，不会留下半成品。",
            size=8, fg=theme.TEXT_MUTED, justify="left",
            wraplength=theme.px(560)).pack(pady=(theme.px(16), 0))

        label = "恢复并重新安装" if record else "开始安装"
        theme.MenuButton(actions, label, self._start_install,
                         size=18, width=360, height=48, bold=True).pack(
            pady=(theme.px(2), 0))
        theme.MenuButton(actions, "返回", self._go_welcome,
                         size=13, width=360, height=40).pack(
            pady=(theme.px(2), 0))

    # -- 第 3 页：安装进度 ---------------------------------------------
    def _page_progress(self, title: str) -> None:
        _page, body, actions = self._new_page(title)

        wrap = tk.Frame(body, bg=theme.PANEL)
        wrap.pack(fill="both", expand=True)

        self._progress_pct = theme.make_label(
            wrap, "0%", size=40, serif=True, weight="bold")
        self._progress_pct.pack(pady=(theme.px(22), theme.px(2)))

        self._progress_bar = theme.ProgressBar(wrap, height=10)
        self._progress_bar.pack(fill="x", padx=theme.px(30), pady=(0, theme.px(10)))

        self._step_label = theme.make_label(wrap, "准备中 ...", size=10,
                                            fg=theme.TEXT_DIM)
        self._step_label.pack()

        log_wrap = tk.Frame(wrap, bg=theme.PANEL)
        log_wrap.pack(fill="x", padx=theme.px(30), pady=(theme.px(16), 0))
        self._log_text = tk.Text(
            log_wrap, height=4, wrap="word", font=theme.mono_font(8),
            bg=theme.PANEL_DEEP, fg=theme.TEXT_MUTED, insertbackground=theme.TEXT_MUTED,
            relief="flat", bd=0, highlightthickness=1,
            highlightbackground=theme.PANEL_EDGE, padx=theme.px(10),
            pady=theme.px(8), state="disabled",
        )
        self._log_text.pack(fill="x")

        if self._log_tail:
            self._log_text.configure(state="normal")
            self._log_text.insert("end", "\n".join(self._log_tail[-4:]))
            self._log_text.configure(state="disabled")

        theme.make_label(actions, "安装过程中请勿关闭窗口", size=8,
                         fg=theme.TEXT_MUTED).pack(pady=(0, theme.px(4)))

    # -- 第 4 页：完成 --------------------------------------------------
    def _page_done(self) -> None:
        result = self.install_result or {}
        action = result.get("action", "install")
        if action == "uninstall":
            self._page_done_uninstall(result)
            return

        _page, body, actions = self._new_page("安装完成")
        version = str(result.get("version") or (self.payload.version if self.payload else ""))
        game = result.get("game_dir") or (str(self._valid_game_dir() or ""))

        mid = tk.Frame(body, bg=theme.PANEL)
        mid.pack(expand=True)

        theme.make_label(mid, f"汉化 v{version} 已安装", size=13).pack(
            pady=(0, theme.px(3)))
        theme.make_label(mid, str(game), size=9, fg=theme.TEXT_MUTED,
                         wraplength=theme.px(560)).pack()

        callout = theme.card(mid)
        callout.pack(pady=(theme.px(18), 0))
        inner = tk.Frame(callout, bg=theme.PANEL_SOFT)
        inner.pack(padx=theme.px(28), pady=theme.px(13))
        theme.make_label(inner, "进入游戏后选择语言", size=9,
                         fg=theme.TEXT_MUTED, bg=theme.PANEL_SOFT).pack()
        theme.make_label(inner, "设置 → 语言 → 文本 → 简体中文", size=14,
                         weight="bold", fg=theme.ACCENT,
                         bg=theme.PANEL_SOFT).pack(pady=(theme.px(4), 0))

        backup = result.get("backup_dir")
        if backup:
            theme.make_label(mid, f"原文件备份：{_pretty_backup_path(game, backup)}",
                             size=8, fg=theme.TEXT_MUTED,
                             wraplength=theme.px(560)).pack(
                pady=(theme.px(14), 0))
        theme.make_label(mid, "如需还原，请在主界面进入「维护 / 恢复原版」。",
                         size=8, fg=theme.TEXT_MUTED).pack(pady=(theme.px(4), 0))

        row = tk.Frame(actions, bg=theme.PANEL)
        row.pack()
        theme.solid_button(row, "启动游戏", self._launch_game, primary=True).pack(
            side="left", padx=theme.px(5))
        theme.solid_button(row, "打开游戏目录", self._open_game_dir).pack(
            side="left", padx=theme.px(5))
        theme.solid_button(row, "关闭", self._on_close).pack(
            side="left", padx=theme.px(5))

    def _page_done_uninstall(self, result: dict) -> None:
        _page, body, actions = self._new_page("已恢复原版")
        mid = tk.Frame(body, bg=theme.PANEL)
        mid.pack(expand=True)
        theme.make_label(mid, "游戏文件已按安装记录恢复为原版。", size=12).pack()
        if result.get("backup_kept") and result.get("backup_dir"):
            theme.make_label(
                mid,
                f"备份目录已保留：{_pretty_backup_path(result.get('game_dir'), result['backup_dir'])}",
                size=8, fg=theme.TEXT_MUTED,
                wraplength=theme.px(560)).pack(pady=(theme.px(14), 0))
        theme.make_label(mid, "如需要，可以重新安装汉化。", size=9,
                         fg=theme.TEXT_MUTED).pack(pady=(theme.px(6), 0))

        row = tk.Frame(actions, bg=theme.PANEL)
        row.pack()
        theme.solid_button(row, "返回主界面", self._go_welcome, primary=True).pack(
            side="left", padx=theme.px(5))
        theme.solid_button(row, "关闭", self._on_close).pack(
            side="left", padx=theme.px(5))

    # -- 维护 / 恢复原版 ------------------------------------------------
    def _page_maintain(self) -> None:
        _page, body, actions = self._new_page("维护 / 恢复原版")
        game = self._valid_game_dir()
        record = core.read_install_record(game) if game else None

        if game is None:
            theme.make_label(body, "请先在首页选择有效的游戏目录。", size=11,
                             fg=theme.WARN).pack(pady=(theme.px(26), 0))
            theme.MenuButton(actions, "返回", self._go_welcome,
                             size=14, width=320, height=42).pack()
            return

        mid = tk.Frame(body, bg=theme.PANEL)
        mid.pack(expand=True)

        info = tk.Frame(mid, bg=theme.PANEL)
        info.pack()
        info.columnconfigure(1, weight=1)

        def add_row(index: int, label: str, value: str,
                    color: str | None = None) -> None:
            theme.make_label(info, label, size=9, fg=theme.TEXT_MUTED).grid(
                row=index, column=0, sticky="ne",
                padx=(0, theme.px(18)), pady=theme.px(5))
            theme.make_label(info, value, size=10, fg=color, justify="left",
                             anchor="w", wraplength=theme.px(470)).grid(
                row=index, column=1, sticky="w", pady=theme.px(5))

        add_row(0, "游戏目录", str(game))
        if record:
            installed_at = str(record.get("installed_at", ""))[:19].replace("T", " ")
            add_row(1, "当前状态", f"已安装汉化 v{record.get('version', '未知')}",
                    color=theme.OK)
            add_row(2, "安装时间", installed_at or "未知")
            add_row(3, "备份目录", _pretty_backup_path(game, record.get("backup_dir")))
        else:
            add_row(1, "当前状态", "原版 · 未检测到汉化安装记录",
                    color=theme.TEXT_MUTED)

        theme.make_label(
            mid, "恢复原版会按安装记录逐个还原文件，并删除汉化新增的文件与安装记录。",
            size=8, fg=theme.TEXT_MUTED, justify="left",
            wraplength=theme.px(560)).pack(pady=(theme.px(16), 0))

        theme.ToggleLabel(
            mid, "恢复后保留备份目录", self.keep_backup_var
        ).pack(pady=(theme.px(10), 0))

        restore_btn = theme.MenuButton(
            actions, "恢复原版", self._start_uninstall,
            size=17, width=360, height=46, bold=True)
        restore_btn.pack(pady=(theme.px(2), 0))
        restore_btn.set_enabled(record is not None)
        theme.MenuButton(actions, "返回", self._go_welcome,
                         size=13, width=360, height=40).pack(
            pady=(theme.px(2), 0))

    # -- 导航 -----------------------------------------------------------
    def _go_welcome(self) -> None:
        if self.busy:
            return
        self.show_page("welcome")

    def _go_confirm(self) -> None:
        if self.busy:
            return
        if self._valid_game_dir() is None:
            messagebox.showwarning("确认安装", "请先选择有效的游戏目录。")
            return
        self.show_page("confirm")

    def _go_maintain(self) -> None:
        if self.busy:
            return
        self.show_page("maintain")

    def _on_escape(self, _event=None) -> None:
        if self.busy:
            return
        if self._page_name in ("confirm", "maintain"):
            self.show_page("welcome")

    # -- 安装 -----------------------------------------------------------
    def _start_install(self) -> None:
        if self.busy:
            return
        if self.payload is None:
            messagebox.showerror("无法安装", "安装数据未加载，无法安装。")
            return
        game = self._valid_game_dir()
        if game is None:
            messagebox.showerror("无法安装", "请先选择有效的游戏目录。")
            return

        payload = self.payload
        reinstall = core.is_installed(game)
        self.current_action = "install"
        self._retry_force = None
        self.install_result = {}
        self._log_tail = []
        self._progress_title = "正在安装汉化"
        self.show_page("progress")

        def task() -> dict:
            def log(message: str) -> None:
                self.queue.put(("log", message, None))

            if reinstall:
                self.queue.put(("log", "检测到旧安装，先恢复原版 ...", None))
                core.uninstall(
                    game, log=log, keep_backup=False,
                    progress=lambda f, m: self.queue.put(
                        ("progress", (f * 0.25, m), None)))
                core_progress = lambda f, m: self.queue.put(  # noqa: E731
                    ("progress", (0.25 + f * 0.75, m), None))
            else:
                core_progress = lambda f, m: self.queue.put(  # noqa: E731
                    ("progress", (f, m), None))

            result = core.install(game, payload, log=log, progress=core_progress)
            result["action"] = "install"
            result["game_dir"] = str(game)
            return result

        self._start_worker(task)

    # -- 恢复原版 -------------------------------------------------------
    def _start_uninstall(self, force: bool = False) -> None:
        if self.busy:
            return
        game = self._valid_game_dir()
        if game is None:
            messagebox.showerror("无法恢复", "请先选择有效的游戏目录。")
            return
        if not core.is_installed(game):
            messagebox.showinfo("无需恢复", "当前目录没有安装记录，已是原版。")
            return
        if not force and not messagebox.askyesno(
            "恢复原版",
            "将按安装记录恢复原版文件，并删除汉化新增的文件。\n\n是否继续？",
        ):
            return

        keep_backup = bool(self.keep_backup_var.get())
        self.current_action = "uninstall"
        self._retry_force = lambda: self._start_uninstall(force=True)
        self.install_result = {}
        self._log_tail = []
        self._progress_title = "正在恢复原版"
        self.show_page("progress")

        def task() -> dict:
            def log(message: str) -> None:
                self.queue.put(("log", message, None))

            def progress(fraction: float, message: str) -> None:
                self.queue.put(("progress", (fraction, message), None))

            result = core.uninstall(
                game, log=log, progress=progress,
                keep_backup=keep_backup, force=force)
            result["action"] = "uninstall"
            result["game_dir"] = str(game)
            return result

        self._start_worker(task)

    # -- 工作线程 / 队列 ------------------------------------------------
    def _start_worker(self, func) -> None:
        self.busy = True

        def runner() -> None:
            try:
                result = func()
                self.queue.put(("done", result, None))
            except Exception as exc:  # noqa: BLE001
                self.queue.put(("error", None, (str(exc), traceback.format_exc())))

        threading.Thread(target=runner, daemon=True).start()

    def _poll_queue(self) -> None:
        try:
            while True:
                kind, payload, extra = self.queue.get_nowait()
                if kind == "log":
                    self._on_worker_log(str(payload))
                elif kind == "progress":
                    fraction, message = payload
                    self._on_worker_progress(float(fraction), str(message or ""))
                elif kind == "done":
                    self._on_task_done(payload or {})
                elif kind == "error":
                    self._on_task_error(extra[0], extra[1])
        except queue.Empty:
            pass
        try:
            self.root.after(80, self._poll_queue)
        except tk.TclError:
            pass

    def _on_worker_log(self, message: str) -> None:
        self._log_tail.append(message)
        del self._log_tail[:-5]
        log_text = getattr(self, "_log_text", None)
        if self._page_name == "progress" and log_text is not None:
            log_text.configure(state="normal")
            log_text.delete("1.0", "end")
            log_text.insert("end", "\n".join(self._log_tail[-4:]))
            log_text.see("end")
            log_text.configure(state="disabled")

    def _on_worker_progress(self, fraction: float, message: str) -> None:
        if self._page_name != "progress":
            return
        percent = int(round(max(0.0, min(1.0, fraction)) * 100))
        bar = getattr(self, "_progress_bar", None)
        if bar is not None:
            bar.set(percent / 100.0)
        label = getattr(self, "_progress_pct", None)
        if label is not None:
            label.configure(text=f"{percent}%")
        step = getattr(self, "_step_label", None)
        if step is not None and message:
            step.configure(text=message)

    def _on_task_done(self, result: dict) -> None:
        self.busy = False
        self.install_result = dict(result)
        if not self.install_result.get("action"):
            self.install_result["action"] = self.current_action or "install"
        self._retry_force = None

        if self._page_name == "progress":
            self._on_worker_progress(1.0, "完成")
        self.root.after(260, lambda: self.show_page("done"))

    def _on_task_error(self, message: str, details: str) -> None:
        self.busy = False
        action = self.current_action
        if os.environ.get("WAVETALE_CHS_DEBUG") and details:
            print(details, file=sys.stderr)

        if action == "uninstall" and self._retry_force is not None:
            if messagebox.askyesno(
                "恢复失败",
                f"{message}\n\n是否尝试强制恢复（忽略备份校验）？",
                icon="warning",
            ):
                retry = self._retry_force
                self._retry_force = None
                self.root.after(60, retry)
                return

        messagebox.showerror("操作失败", message)
        self.show_page("confirm" if action == "install" else "maintain")

    # -- 完成后动作 -----------------------------------------------------
    def _game_path_for_action(self) -> Path | None:
        raw = (self.install_result or {}).get("game_dir")
        if raw:
            return Path(raw)
        return self._valid_game_dir()

    def _launch_game(self) -> None:
        game = self._game_path_for_action()
        if game is None:
            messagebox.showerror("启动游戏", "未找到游戏目录。")
            return
        exe = game / core.GAME_EXE
        if not exe.is_file():
            messagebox.showerror("启动游戏", f"未找到 {core.GAME_EXE}：{exe}")
            return
        try:
            os.startfile(str(exe))  # type: ignore[attr-defined]
        except OSError as exc:
            messagebox.showerror("启动游戏", f"启动失败：{exc}")

    def _open_game_dir(self) -> None:
        game = self._game_path_for_action()
        if game is None or not game.is_dir():
            messagebox.showerror("打开目录", "未找到游戏目录。")
            return
        try:
            os.startfile(str(game))  # type: ignore[attr-defined]
        except OSError as exc:
            messagebox.showerror("打开目录", f"打开失败：{exc}")

    # -- 关闭 -----------------------------------------------------------
    def _on_close(self) -> None:
        if self.busy:
            messagebox.showinfo(
                APP_TITLE,
                "安装/恢复正在进行，请等待完成后再关闭窗口。",
            )
            return
        self.root.destroy()


# --------------------------------------------------------------------------
# 自检 / 入口
# --------------------------------------------------------------------------

def _write_selftest_result(path: str, result: dict) -> None:
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if path in ("-", ""):
        try:
            print(text)
        except Exception:
            pass
        return
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")


def run_selftest(payload_path: Path | None, out_path: str) -> int:
    if payload_path is None:
        result = {
            "ok": False,
            "error": "未找到 payload",
            "frozen": bool(getattr(sys, "frozen", False)),
            "argv": sys.argv,
        }
        _write_selftest_result(out_path, result)
        return 1

    work = tempfile.mkdtemp(prefix="wavetale_chs_selftest_")
    try:
        result = selftest.run_self_test(payload_path, work_root=work, log=None)
    except Exception as exc:  # noqa: BLE001
        result = {
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(),
        }
    result["frozen"] = bool(getattr(sys, "frozen", False))
    result["executable"] = sys.executable
    result["payload_resolved"] = str(payload_path)
    result["installer_version"] = APP_VERSION
    _write_selftest_result(out_path, result)
    return 0 if result.get("ok") else 1


def _enable_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()  # type: ignore[attr-defined]
    except Exception:
        pass


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=APP_TITLE, add_help=True)
    parser.add_argument("--selftest", nargs="?", const="-", default=None,
                        help="运行自检并写出 JSON 结果（不打开窗口）")
    parser.add_argument("--payload", default=None, help="指定 payload.zip 或 payload 目录")
    parser.add_argument("--demo", action="store_true",
                        help=argparse.SUPPRESS)  # 开发/截图：自动翻页（需 WAVETALE_CHS_GAME_DIR）
    args = parser.parse_args(argv)

    payload_path = resolve_payload(args.payload)

    if args.selftest is not None:
        return run_selftest(payload_path, args.selftest)

    _enable_dpi_awareness()

    root = tk.Tk()
    root.withdraw()
    if payload_path is None:
        messagebox.showerror(
            APP_TITLE,
            "未找到安装数据（payload.zip）。\n\n"
            "请确认安装器文件完整，或重新下载。\n"
            f"程序位置：{sys.executable}",
        )
        root.destroy()
        return 1

    icon = Path(__file__).resolve().parent / "icon.ico"
    if icon.is_file():
        try:
            root.iconbitmap(default=str(icon))
        except tk.TclError:
            pass

    app = InstallerApp(root, payload_path)
    width, height = app.window_size
    screen_w = root.winfo_screenwidth()
    screen_h = root.winfo_screenheight()
    x = max(0, (screen_w - width) // 2)
    y = max(0, (screen_h - height) // 2 - int(18 * app.scale))
    root.geometry(f"{width}x{height}+{x}+{y}")
    root.resizable(False, False)
    root.deiconify()
    root.lift()
    root.after(20, app._redraw_background)
    if args.demo and os.environ.get("WAVETALE_CHS_GAME_DIR"):
        # 仅用于文档截图 / 冒烟测试：自动从欢迎页走到确认页并开始安装。
        root.after(1400, app._go_confirm)
        root.after(2800, app._start_install)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
