"""Wavetale 简体中文汉化安装器 —— 单文件窗口程序入口。

游戏菜单风格的四页向导：
  1. 欢迎 / 选择游戏目录
  2. 确认安装
  3. 安装进度（独立页面，不混入其它功能）
  4. 完成
另有独立的「维护 / 恢复原版」页面。

界面为居中的磨砂玻璃面板：整窗背景与面板都用 Pillow 预先绘制成位图，
面板区域取背景 → 高斯模糊 → 叠加深色半透明 → 圆角，页面文字直接绘制在
Canvas 上，因此面板能透出背景的紫粉色块与落日光晕。

用法：
  python installer/installer.py                  # 开发模式 GUI
  python installer/installer.py --selftest out.json
  Wavetale_CHS_Setup.exe                         # 发布版 GUI
  Wavetale_CHS_Setup.exe --selftest out.json     # 发布版自检（无窗口）
"""

from __future__ import annotations

import argparse
import json
import math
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
APP_VERSION = "1.2.0"

PANEL_WIDTH_RATIO = 0.665
PANEL_HEIGHT_RATIO = 0.84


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
        self._page_widgets: list[tk.Widget] = []
        self._keep_trace: str | None = None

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
        # 整窗 Canvas：背景图、磨砂面板图、页面文字/控件全部画在这里。
        self.canvas = tk.Canvas(
            self.root, bg=theme.SKY_STOPS[0][1], highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self._on_canvas_configure)

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.bind("<Escape>", self._on_escape)

    def _panel_box(self, width: int | None = None,
                   height: int | None = None) -> tuple[int, int, int, int]:
        """返回居中面板的 (x, y, 宽, 高)，尺寸约为窗口的 66.5% × 84%。"""
        if width is None or height is None:
            wall_w = self.canvas.winfo_width()
            wall_h = self.canvas.winfo_height()
            if wall_w < 200 or wall_h < 200:
                wall_w, wall_h = self.window_size
            width = wall_w if width is None else width
            height = wall_h if height is None else height
        panel_w = max(int(round(width * PANEL_WIDTH_RATIO)), 2)
        panel_h = max(int(round(height * PANEL_HEIGHT_RATIO)), 2)
        return (width - panel_w) // 2, (height - panel_h) // 2, panel_w, panel_h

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
        box = self._panel_box(width, height)
        bg_photo, chrome_photo = theme.build_chrome(
            self.root, width, height, box)

        self.canvas.delete("bg")
        self.canvas.delete("chrome")
        if bg_photo is not None:
            self.canvas.create_image(0, 0, anchor="nw", image=bg_photo, tags="bg")
        else:  # Pillow 不可用时的矢量兜底
            theme.draw_background(self.canvas, width, height)

        if chrome_photo is not None:
            self.canvas.create_image(
                0, 0, anchor="nw", image=chrome_photo, tags="chrome")
        else:
            x, y, panel_w, panel_h = box
            self.canvas.create_rectangle(
                x, y, x + panel_w, y + panel_h,
                fill=theme.PANEL, outline=theme.PANEL_EDGE, tags="chrome")

        # 背景在下、面板覆盖图居中、页面内容始终最上层
        self.canvas.tag_lower("chrome")
        self.canvas.tag_lower("bg")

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
            try:
                self.canvas.itemconfigure(self.path_status, text=text, fill=color)
            except tk.TclError:
                self.path_status = None
        if getattr(self, "start_btn", None) is not None:
            enabled = game is not None and self.payload is not None
            self.start_btn.set_enabled(enabled)
            if game is not None and core.is_installed(game):
                self.start_btn.set_text("重新安装")
            else:
                self.start_btn.set_text("开始安装")

    # -- 页面绘制基础 ---------------------------------------------------
    def _clear_page(self) -> None:
        self.canvas.delete("page")
        for widget in self._page_widgets:
            try:
                widget.destroy()
            except tk.TclError:
                pass
        self._page_widgets = []
        if self._keep_trace is not None:
            try:
                self.keep_backup_var.trace_remove("write", self._keep_trace)
            except (tk.TclError, ValueError):
                pass
            self._keep_trace = None
        self.path_status = None
        self.start_btn = None
        self.path_entry = None
        self._log_text = None
        self._progress_pct = None
        self._step_label = None
        self._bar_geom = None
        self._keep_toggle = None

    def _text(self, x: float, y: float, text: str, size: float = 10,
              fg: str | None = None, weight: str = "normal",
              serif: bool = False, anchor: str = "center",
              width: int | None = None,
              justify: str = "center") -> int:
        font = theme.serif_font(size, weight) if serif else theme.ui_font(
            size, weight)
        options = dict(text=text, font=font, fill=fg or theme.TEXT,
                       anchor=anchor, tags="page")
        if width is not None:
            options["width"] = int(width)
            options["justify"] = justify
        return self.canvas.create_text(x, y, **options)

    def _divider(self, x: float, y: float, width: int) -> int:
        return self.canvas.create_line(
            x - width / 2, y, x + width / 2, y,
            fill=theme.PANEL_EDGE, width=max(1, theme.px(1)), tags="page")

    def _add_window(self, widget: tk.Widget, x: float, y: float,
                    anchor: str = "center", width: int | None = None,
                    height: int | None = None) -> int:
        options = dict(window=widget, anchor=anchor, tags="page")
        if width is not None:
            options["width"] = int(width)
        if height is not None:
            options["height"] = int(height)
        self._page_widgets.append(widget)
        return self.canvas.create_window(x, y, **options)

    def _round_rect(self, x0: float, y0: float, x1: float, y1: float,
                    radius: float, fill: str, outline: str | None = None,
                    tags=("page",)) -> int:
        points: list[float] = []
        corners = (
            (x0 + radius, y0 + radius, 180),
            (x1 - radius, y0 + radius, 270),
            (x1 - radius, y1 - radius, 0),
            (x0 + radius, y1 - radius, 90),
        )
        for cx, cy, start in corners:
            for index in range(9):
                angle = math.radians(start + index * 90 / 8)
                points.extend((cx + radius * math.cos(angle),
                               cy + radius * math.sin(angle)))
        return self.canvas.create_polygon(
            *points, smooth=True, fill=fill, outline=outline or "",
            width=1, tags=tags)

    def _new_page(self, title: str | None):
        self._clear_page()
        self._x0, self._y0, self._panel_w, self._panel_h = self._panel_box()
        self._x1 = self._x0 + self._panel_w
        self._y1 = self._y0 + self._panel_h
        self._cx = self._x0 + self._panel_w / 2
        self._pad = theme.px(52)
        self._left = self._x0 + self._pad
        self._right = self._x1 - self._pad
        self._lx = self._x0 + theme.px(96)
        self._vx = self._x0 + theme.px(140)

        content_top = self._y0 + theme.px(34)
        if title:
            self._text(self._cx, self._y0 + theme.px(58), title,
                       size=23, weight="bold")
            self._divider(self._cx, self._y0 + theme.px(88), 210)
            content_top = self._y0 + theme.px(116)
        self._draw_footer()
        return content_top

    def _draw_footer(self) -> None:
        y = self._y1 - theme.px(36)
        self.canvas.create_line(
            self._left, y, self._right, y,
            fill=theme.PANEL_EDGE, width=max(1, theme.px(1)), tags="page")
        self._text(self._left, y + theme.px(16),
                   "Wavetale 简体中文汉化 · 安装向导",
                   size=8, fg=theme.TEXT_MUTED, anchor="w")
        self._text(self._right, y + theme.px(16), f"v{APP_VERSION}",
                   size=8, fg=theme.TEXT_MUTED, anchor="e")

    def _info_row(self, y: float, label: str, value: str,
                  size: float = 10, color: str | None = None,
                  wrap: int | None = None) -> float:
        lab = self._text(self._lx, y, label, size=9,
                         fg=theme.TEXT_MUTED, anchor="ne")
        val = self._text(self._vx, y, value, size=size, fg=color,
                         anchor="nw", width=wrap or theme.px(540),
                         justify="left")
        lab_box = self.canvas.bbox(lab) or (0, 0, 0, y)
        val_box = self.canvas.bbox(val) or (0, 0, 0, y)
        return max(lab_box[3], val_box[3]) + theme.px(9)

    def _bottom_actions(self, y: float, specs) -> None:
        """在水平方向居中排列一组实色小按钮。"""
        buttons = []
        widths = []
        for text, command, primary in specs:
            button = theme.solid_button(
                self.canvas, text, command, primary=primary)
            buttons.append(button)
            widths.append(max(button.winfo_reqwidth(), theme.px(60)))
        gap = theme.px(10)
        x = self._cx - (sum(widths) + gap * (len(buttons) - 1)) / 2
        for button, width in zip(buttons, widths):
            self._add_window(button, x, y, anchor="w")
            x += width + gap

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
        self._new_page(None)
        cx, y0 = self._cx, self._y0

        self._text(cx, y0 + theme.px(66), "Wavetale", size=46,
                   serif=True, weight="bold")
        self._text(cx, y0 + theme.px(112), "简体中文汉化", size=18)
        self._divider(cx, y0 + theme.px(136), 300)
        self._text(cx, y0 + theme.px(158),
                   "为 Steam 正版《Wavetale》加入中文文本与语言菜单",
                   size=10, fg=theme.TEXT_DIM)

        self._text(cx, y0 + theme.px(196), "游 戏 目 录", size=9,
                   fg=theme.TEXT_MUTED)

        row_y = y0 + theme.px(226)
        entry_w, entry_h = theme.px(380), theme.px(32)
        auto_btn = theme.solid_button(
            self.canvas, "自动检测", self._auto_detect, size=9)
        browse_btn = theme.solid_button(
            self.canvas, "浏览 ...", self._browse, size=9)
        gap_a = theme.px(8)
        gap_b = theme.px(6)
        group_w = (entry_w + gap_a + auto_btn.winfo_reqwidth()
                   + gap_b + browse_btn.winfo_reqwidth())
        row_x = cx - group_w / 2

        entry_wrap = tk.Frame(
            self.canvas, bg=theme.PANEL_DEEP, width=entry_w, height=entry_h,
            highlightthickness=1, highlightbackground=theme.PANEL_EDGE)
        entry_wrap.pack_propagate(False)
        self.path_entry = theme.make_entry(entry_wrap, self.path_var, width=40)
        self.path_entry.pack(fill="both", expand=True,
                             padx=theme.px(9), pady=theme.px(4))
        self._add_window(entry_wrap, row_x, row_y, anchor="w")

        auto_x = row_x + entry_w + gap_a
        self._add_window(auto_btn, auto_x, row_y, anchor="w")
        self._add_window(browse_btn,
                         auto_x + auto_btn.winfo_reqwidth() + gap_b,
                         row_y, anchor="w")

        self.path_status = self._text(cx, y0 + theme.px(268), "", size=9)
        self._text(cx, y0 + theme.px(288), self.payload_note, size=8,
                   fg=theme.TEXT_MUTED)

        self.start_btn = theme.CanvasMenuButton(
            self.canvas, "开始安装", cx, y0 + theme.px(386),
            self._go_confirm, size=19, bold=True)
        theme.CanvasMenuButton(
            self.canvas, "维护 / 恢复原版", cx, y0 + theme.px(444),
            self._go_maintain, size=14)
        theme.CanvasMenuButton(
            self.canvas, "退出", cx, y0 + theme.px(492),
            self._on_close, size=14)

        self.path_entry.bind("<FocusOut>", lambda _e: self._refresh_path_ui())
        self.path_entry.bind("<Return>", lambda _e: self._refresh_path_ui())
        self.path_entry.bind("<KeyRelease>", lambda _e: self._refresh_path_ui())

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
        top = self._new_page("确认安装")
        game = self._valid_game_dir()
        if game is None or self.payload is None:
            self._text(self._cx, self._y0 + theme.px(280),
                       "请先在首页选择有效的游戏目录。", size=11,
                       fg=theme.WARN)
            theme.CanvasMenuButton(
                self.canvas, "返回", self._cx, self._y1 - theme.px(120),
                self._go_welcome, size=14)
            return

        payload = self.payload
        record = core.read_install_record(game)

        y = top + theme.px(4)
        y = self._info_row(y, "游戏目录", str(game))
        y = self._info_row(y, "汉化版本", f"v{payload.version}")
        y = self._info_row(
            y, "安装文件",
            f"{len(payload.files)} 个\n" + "、".join(payload.file_names()))
        y = self._info_row(
            y, "备份位置", "Wavetale_Data\\.chs_backup\\<时间戳>\\")

        if record:
            self._text(
                self._cx, y + theme.px(6),
                f"已检测到汉化 v{record.get('version', '未知')}，"
                "安装前会先恢复原版文件，再安装新版本。",
                size=9, fg=theme.WARN, anchor="n", width=theme.px(560),
                justify="center")
            y += theme.px(52)

        self._text(
            self._cx, y + theme.px(8),
            "安装前会自动备份将被覆盖的原文件；任一步失败都会自动回滚，"
            "不会留下半成品。",
            size=8, fg=theme.TEXT_MUTED, anchor="n", width=theme.px(540),
            justify="center")

        label = "恢复并重新安装" if record else "开始安装"
        theme.CanvasMenuButton(
            self.canvas, label, self._cx, self._y1 - theme.px(126),
            self._start_install, size=18, bold=True)
        theme.CanvasMenuButton(
            self.canvas, "返回", self._cx, self._y1 - theme.px(74),
            self._go_welcome, size=13)

    # -- 第 3 页：安装进度 ---------------------------------------------
    def _page_progress(self, title: str) -> None:
        self._new_page(title)

        bar_w = theme.px(560)
        self._progress_pct = self._text(
            self._cx, self._y0 + theme.px(186), "0%",
            size=40, serif=True, weight="bold")
        self._bar_geom = (self._cx - bar_w / 2, self._y0 + theme.px(230),
                          bar_w, theme.px(10))
        self._render_progress(0.0)

        self._step_label = self._text(
            self._cx, self._y0 + theme.px(262), "准备中 ...", size=10,
            fg=theme.TEXT_DIM)

        log_wrap = theme.px(560)
        self._log_text = tk.Text(
            self.canvas, height=4, wrap="word", font=theme.mono_font(8),
            bg=theme.PANEL_DEEP, fg=theme.TEXT_MUTED,
            insertbackground=theme.TEXT_MUTED, relief="flat", bd=0,
            highlightthickness=1, highlightbackground=theme.PANEL_EDGE,
            padx=theme.px(10), pady=theme.px(8), state="disabled",
        )
        self._add_window(self._log_text, self._cx,
                         self._y0 + theme.px(318), anchor="n",
                         width=log_wrap, height=theme.px(100))
        if self._log_tail:
            self._log_text.configure(state="normal")
            self._log_text.insert("end", "\n".join(self._log_tail[-4:]))
            self._log_text.configure(state="disabled")

        self._text(self._cx, self._y1 - theme.px(66),
                   "安装过程中请勿关闭窗口", size=8, fg=theme.TEXT_MUTED)

    def _pill(self, x0: float, y0: float, x1: float, y1: float,
              color: str) -> None:
        radius = max((y1 - y0) / 2, 1)
        tags = ("page", "pbar")
        self.canvas.create_oval(x0, y0, x0 + 2 * radius, y1,
                                fill=color, outline="", tags=tags)
        self.canvas.create_oval(x1 - 2 * radius, y0, x1, y1,
                                fill=color, outline="", tags=tags)
        self.canvas.create_rectangle(x0 + radius, y0, x1 - radius, y1,
                                     fill=color, outline="", tags=tags)

    def _render_progress(self, fraction: float) -> None:
        if not getattr(self, "_bar_geom", None):
            return
        x, y, width, height = self._bar_geom
        self.canvas.delete("pbar")
        self._pill(x, y, x + width, y + height, theme.TROUGH)
        fraction = max(0.0, min(1.0, float(fraction)))
        if fraction <= 0:
            return
        fill_width = max(height, width * fraction)
        self._pill(x, y, x + min(fill_width, width), y + height, theme.BAR)

    # -- 第 4 页：完成 --------------------------------------------------
    def _page_done(self) -> None:
        result = self.install_result or {}
        action = result.get("action", "install")
        if action == "uninstall":
            self._page_done_uninstall(result)
            return

        self._new_page("安装完成")
        version = str(result.get("version")
                      or (self.payload.version if self.payload else ""))
        game = result.get("game_dir") or (str(self._valid_game_dir() or ""))

        self._text(self._cx, self._y0 + theme.px(118),
                   f"汉化 v{version} 已安装", size=13)
        self._text(self._cx, self._y0 + theme.px(146), str(game), size=9,
                   fg=theme.TEXT_MUTED, anchor="n", width=theme.px(540),
                   justify="center")

        card_w, card_h = theme.px(460), theme.px(108)
        card_x = self._cx - card_w / 2
        card_y = self._y0 + theme.px(196)
        self._round_rect(card_x, card_y, card_x + card_w, card_y + card_h,
                         theme.px(10), theme.PANEL_SOFT, theme.PANEL_EDGE)
        self._text(self._cx, card_y + theme.px(32),
                   "进入游戏后选择语言", size=9, fg=theme.TEXT_MUTED)
        self._text(self._cx, card_y + theme.px(64),
                   "设置 → 语言 → 文本 → 简体中文", size=14,
                   weight="bold", fg=theme.ACCENT)

        backup = result.get("backup_dir")
        text_y = card_y + card_h + theme.px(18)
        if backup:
            self._text(self._cx, text_y,
                       f"原文件备份：{_pretty_backup_path(game, backup)}",
                       size=8, fg=theme.TEXT_MUTED, anchor="n",
                       width=theme.px(540), justify="center")
            text_y += theme.px(24)
        self._text(self._cx, text_y,
                   "如需还原，请在主界面进入「维护 / 恢复原版」。",
                   size=8, fg=theme.TEXT_MUTED)

        self._bottom_actions(self._y1 - theme.px(72), [
            ("启动游戏", self._launch_game, True),
            ("打开游戏目录", self._open_game_dir, False),
            ("关闭", self._on_close, False),
        ])

    def _page_done_uninstall(self, result: dict) -> None:
        self._new_page("已恢复原版")
        self._text(self._cx, self._y0 + theme.px(170),
                   "游戏文件已按安装记录恢复为原版。", size=12)
        if result.get("backup_kept") and result.get("backup_dir"):
            self._text(
                self._cx, self._y0 + theme.px(210),
                f"备份目录已保留："
                f"{_pretty_backup_path(result.get('game_dir'), result['backup_dir'])}",
                size=8, fg=theme.TEXT_MUTED, anchor="n",
                width=theme.px(540), justify="center")
        self._text(self._cx, self._y0 + theme.px(270),
                   "如需要，可以重新安装汉化。", size=9,
                   fg=theme.TEXT_MUTED)

        self._bottom_actions(self._y1 - theme.px(72), [
            ("返回主界面", self._go_welcome, True),
            ("关闭", self._on_close, False),
        ])

    # -- 维护 / 恢复原版 ------------------------------------------------
    def _page_maintain(self) -> None:
        top = self._new_page("维护 / 恢复原版")
        game = self._valid_game_dir()
        record = core.read_install_record(game) if game else None

        if game is None:
            self._text(self._cx, self._y0 + theme.px(280),
                       "请先在首页选择有效的游戏目录。", size=11,
                       fg=theme.WARN)
            theme.CanvasMenuButton(
                self.canvas, "返回", self._cx, self._y1 - theme.px(120),
                self._go_welcome, size=14)
            return

        y = top + theme.px(4)
        y = self._info_row(y, "游戏目录", str(game))
        if record:
            installed_at = str(record.get("installed_at", ""))[:19].replace(
                "T", " ")
            y = self._info_row(
                y, "当前状态", f"已安装汉化 v{record.get('version', '未知')}",
                color=theme.OK)
            y = self._info_row(y, "安装时间", installed_at or "未知")
            y = self._info_row(
                y, "备份目录", _pretty_backup_path(game, record.get("backup_dir")))
        else:
            y = self._info_row(
                y, "当前状态", "原版 · 未检测到汉化安装记录",
                color=theme.TEXT_MUTED)

        self._text(
            self._cx, y + theme.px(10),
            "恢复原版会按安装记录逐个还原文件，并删除汉化新增的文件与安装记录。",
            size=8, fg=theme.TEXT_MUTED, anchor="n", width=theme.px(540),
            justify="center")

        toggle_y = y + theme.px(54)
        self._keep_toggle = self._text(self._cx, toggle_y, "", size=9)

        def sync_toggle(*_args) -> None:
            if self._keep_toggle is None:
                return
            try:
                on = bool(self.keep_backup_var.get())
                self.canvas.itemconfigure(
                    self._keep_toggle,
                    text=("■  " if on else "□  ") + "恢复后保留备份目录",
                    fill=theme.ACCENT if on else theme.TEXT_DIM)
            except tk.TclError:
                pass

        self._keep_trace = self.keep_backup_var.trace_add(
            "write", sync_toggle)
        sync_toggle()
        self.canvas.tag_bind(
            self._keep_toggle, "<Button-1>",
            lambda _e: self.keep_backup_var.set(
                not self.keep_backup_var.get()))

        restore_btn = theme.CanvasMenuButton(
            self.canvas, "恢复原版", self._cx, self._y1 - theme.px(126),
            self._start_uninstall, size=17, bold=True)
        restore_btn.set_enabled(record is not None)
        theme.CanvasMenuButton(
            self.canvas, "返回", self._cx, self._y1 - theme.px(74),
            self._go_welcome, size=13)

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
        self._render_progress(percent / 100.0)
        if getattr(self, "_progress_pct", None) is not None:
            try:
                self.canvas.itemconfigure(
                    self._progress_pct, text=f"{percent}%")
            except tk.TclError:
                pass
        if getattr(self, "_step_label", None) is not None and message:
            try:
                self.canvas.itemconfigure(self._step_label, text=message)
            except tk.TclError:
                pass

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
