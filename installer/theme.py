"""安装器视觉主题：配色、字体、背景绘制、控件工厂。

设计参考游戏主菜单：紫粉色天空 / 落日、深色半透明矩形面板、
居中大标题、标题下细横线、大字号菜单项、大量留白。
只使用 Tkinter 标准库，不引入第三方 UI 依赖。
"""

from __future__ import annotations

import math
import random
import tkinter as tk
from tkinter import font as tkfont

# --------------------------------------------------------------------------
# 调色板（取自 docs/assets/main-menu.png 的色感）
# --------------------------------------------------------------------------

SKY_STOPS = (
    (0.00, "#9d76a8"),
    (0.10, "#b483b0"),
    (0.28, "#cd97b5"),
    (0.48, "#e3b0bd"),
    (0.60, "#f2c8c6"),
    (0.70, "#f7d9ce"),
    (0.745, "#e8b3bd"),
    (0.80, "#c98ba7"),
    (0.88, "#9a6488"),
    (1.00, "#5c3a5f"),
)

WATER_STOPS = (
    (0.00, "#efc2c6"),
    (0.06, "#d99fb4"),
    (0.30, "#b3729a"),
    (0.62, "#835079"),
    (1.00, "#4d2f55"),
)

SUN = "#fff8dc"

PANEL = "#634d5e"
PANEL_EDGE = "#9a7f95"
PANEL_HOVER = "#7a5f72"
PANEL_SOFT = "#574152"
PANEL_DEEP = "#4c3849"

TEXT = "#fdf7fb"
TEXT_DIM = "#dcc8d5"
TEXT_MUTED = "#baa2b2"
ACCENT = "#ffd7e7"
ACCENT_STRONG = "#f2b0cb"
ACCENT_DARK = "#3c2337"

OK = "#bceccb"
WARN = "#f7d9a0"
ERROR = "#ffb4b4"

TROUGH = "#4a3747"
BAR = "#f0aecb"

# 天空中的大块花瓣 / 云影：(归一化点集, 目标色, 混合比例)
CLOUD_SHAPES = (
    (((0.015, 0.02), (0.26, -0.05), (0.34, 0.10), (0.10, 0.19)), "#c58cc0", 0.16),
    (((0.30, -0.06), (0.63, -0.02), (0.58, 0.09), (0.36, 0.07)), "#8f6294", 0.13),
    (((0.66, -0.05), (0.99, 0.01), (0.88, 0.17), (0.70, 0.11)), "#d79ec6", 0.15),
    (((0.03, 0.30), (0.23, 0.22), (0.26, 0.33), (0.09, 0.38)), "#bf85b4", 0.12),
    (((0.72, 0.20), (0.98, 0.16), (1.02, 0.30), (0.76, 0.31)), "#c98fb2", 0.10),
)

_state = {
    "ui": "Microsoft YaHei UI",
    "serif": "Georgia",
    "mono": "Consolas",
    "scale": 1.0,
}


def init(root: tk.Misc, scale: float = 1.0) -> None:
    """探测可用字体并记录界面缩放比例。"""
    _state["scale"] = max(0.7, float(scale))
    try:
        families = set(tkfont.families(root))
    except tk.TclError:
        families = set()

    def pick(candidates, fallback):
        for name in candidates:
            if name in families:
                return name
        return fallback

    _state["ui"] = pick(
        ("Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", "Arial"),
        "TkDefaultFont",
    )
    _state["serif"] = pick(
        ("Georgia", "Times New Roman", "Cambria", "Book Antiqua"),
        _state["ui"],
    )
    _state["mono"] = pick(
        ("Cascadia Mono", "Consolas", "Lucida Console", "Courier New"),
        "TkFixedFont",
    )


def px(value: float) -> int:
    return int(round(value * _state["scale"]))


def ui_font(size: float, weight: str = "normal", slant: str = "roman"):
    spec: list = [_state["ui"], size]
    if weight != "normal":
        spec.append(weight)
    if slant != "roman":
        spec.append(slant)
    return tuple(spec)


def serif_font(size: float, weight: str = "normal", slant: str = "roman"):
    spec: list = [_state["serif"], size]
    if weight != "normal":
        spec.append(weight)
    if slant != "roman":
        spec.append(slant)
    return tuple(spec)


def mono_font(size: float):
    return (_state["mono"], size)


# --------------------------------------------------------------------------
# 颜色工具
# --------------------------------------------------------------------------

def _to_rgb(color: str) -> tuple[int, int, int]:
    color = color.lstrip("#")
    return int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16)


def blend(color_a: str, color_b: str, t: float) -> str:
    """按比例 t（0..1）把 color_a 混向 color_b。"""
    t = max(0.0, min(1.0, float(t)))
    ar, ag, ab = _to_rgb(color_a)
    br, bg, bb = _to_rgb(color_b)
    return "#%02x%02x%02x" % (
        int(round(ar + (br - ar) * t)),
        int(round(ag + (bg - ag) * t)),
        int(round(ab + (bb - ab) * t)),
    )


def palette_color(stops, t: float) -> str:
    t = max(0.0, min(1.0, float(t)))
    for index in range(len(stops) - 1):
        t0, c0 = stops[index]
        t1, c1 = stops[index + 1]
        if t <= t1:
            span = max(t1 - t0, 1e-6)
            return blend(c0, c1, (t - t0) / span)
    return stops[-1][1]


# --------------------------------------------------------------------------
# 背景：渐变天空 + 花瓣云影 + 落日 + 波光
# --------------------------------------------------------------------------

def draw_background(canvas: tk.Canvas, width: int, height: int) -> None:
    canvas.delete("bg")
    w = max(int(width), 2)
    h = max(int(height), 2)

    bands = max(96, h // 5)
    for index in range(bands):
        t = index / max(bands - 1, 1)
        y0 = int(index * h / bands)
        y1 = int((index + 1) * h / bands) + 1
        canvas.create_rectangle(
            0, y0, w, y1, fill=palette_color(SKY_STOPS, t), outline="", tags="bg")

    for points, tint, alpha in CLOUD_SHAPES:
        coords: list[float] = []
        for x, y in points:
            coords.extend((x * w, y * h))
        mid_t = sum(p[1] for p in points) / len(points)
        base = palette_color(SKY_STOPS, max(0.0, min(1.0, mid_t)))
        canvas.create_polygon(
            *coords, smooth=True, fill=blend(base, tint, alpha), outline="", tags="bg")

    horizon = int(h * 0.745)
    sun_r = min(w, h) * 0.105
    sun_x = w * 0.175
    sun_y = horizon - h * 0.004

    glow_base = palette_color(SKY_STOPS, 0.72)
    for index in range(11, 0, -1):
        k = 1.0 + index * 0.08
        alpha = 0.03 + 0.035 * (11 - index)
        canvas.create_oval(
            sun_x - sun_r * k, sun_y - sun_r * k,
            sun_x + sun_r * k, sun_y + sun_r * k,
            fill=blend(glow_base, SUN, alpha), outline="", tags="bg")
    canvas.create_oval(
        sun_x - sun_r, sun_y - sun_r, sun_x + sun_r, sun_y + sun_r,
        fill=SUN, outline="", tags="bg")

    water_h = max(h - horizon, 2)
    wbands = max(40, int(water_h / 4))
    for index in range(wbands):
        t = index / max(wbands - 1, 1)
        y0 = horizon + int(index * water_h / wbands)
        y1 = horizon + int((index + 1) * water_h / wbands) + 1
        canvas.create_rectangle(
            0, y0, w, y1, fill=palette_color(WATER_STOPS, t), outline="", tags="bg")

    # 落日倒影
    for index in range(12):
        t = index / 12.0
        y = horizon + t * water_h * 0.9
        half = water_h * 0.018
        rw = sun_r * (1.3 - t * 0.9)
        color = blend(palette_color(WATER_STOPS, t * 0.9), SUN, 0.55 - t * 0.45)
        canvas.create_oval(
            sun_x - rw, y - half, sun_x + rw, y + half,
            fill=color, outline="", tags="bg")

    # 水面细碎反光
    rng = random.Random(20261209)
    for _ in range(52):
        t = rng.uniform(0.03, 0.98)
        y = horizon + t * water_h
        length = rng.uniform(0.02, 0.13) * w
        x = rng.uniform(-0.02 * w, w - length)
        color = blend(
            palette_color(WATER_STOPS, t), "#ffe6ee",
            rng.uniform(0.12, 0.38) * (1 - t * 0.55),
        )
        canvas.create_line(x, y, x + length, y, fill=color, width=1, tags="bg")

    # 柔和波浪带
    for t, amp, alpha in ((0.10, 0.010, 0.30), (0.26, 0.014, 0.22),
                          (0.46, 0.018, 0.16), (0.70, 0.022, 0.12)):
        y = horizon + t * water_h
        top: list[float] = []
        bottom: list[float] = []
        steps = 10
        for index in range(steps + 1):
            x = w * index / steps
            offset = math.sin(index * 0.9 + t * 8) * water_h * amp
            top.extend((x, y + offset))
        for index in range(steps, -1, -1):
            x = w * index / steps
            offset = math.sin(index * 0.9 + t * 8) * water_h * amp
            bottom.extend((x, y + offset + water_h * 0.022))
        color = blend(palette_color(WATER_STOPS, t), "#ffdbe6", alpha)
        canvas.create_polygon(
            *(top + bottom), smooth=True, fill=color, outline="", tags="bg")


# --------------------------------------------------------------------------
# 控件工厂
# --------------------------------------------------------------------------

def make_label(parent, text: str = "", size: float = 10, fg: str | None = None,
               bg: str | None = None, weight: str = "normal",
               serif: bool = False, **kwargs) -> tk.Label:
    family_font = serif_font(size, weight) if serif else ui_font(size, weight)
    return tk.Label(
        parent, text=text, font=family_font,
        fg=fg or TEXT, bg=bg or PANEL, bd=0, highlightthickness=0, **kwargs)


def divider(parent, width: int = 240, color: str | None = None) -> tk.Frame:
    line = tk.Frame(parent, bg=color or PANEL_EDGE, height=1, width=px(width))
    return line


def make_entry(parent, textvariable, width: int = 46) -> tk.Entry:
    return tk.Entry(
        parent, textvariable=textvariable, width=width,
        font=ui_font(9), bg=PANEL_DEEP, fg=TEXT,
        insertbackground=ACCENT, relief="flat", bd=0,
        highlightthickness=0, selectbackground="#8b6482",
        selectforeground=TEXT,
    )


class ProgressBar(tk.Canvas):
    """自绘的细长进度条（避免 ttk 主题边框出现白线）。"""

    def __init__(self, parent, height: float = 10):
        super().__init__(parent, bg=PANEL, height=px(height),
                         highlightthickness=0, bd=0, xscrollincrement=1)
        self._value = 0.0
        self.bind("<Configure>", lambda _e: self._render())

    def set(self, value: float) -> None:
        self._value = max(0.0, min(1.0, float(value)))
        self._render()

    def _pill(self, x0: float, y0: float, x1: float, y1: float, color: str) -> None:
        radius = min((y1 - y0) / 2, max((x1 - x0) / 2, 1))
        self.create_oval(x0, y0, x0 + 2 * radius, y1, fill=color, outline="")
        self.create_oval(x1 - 2 * radius, y0, x1, y1, fill=color, outline="")
        self.create_rectangle(x0 + radius, y0, x1 - radius, y1,
                              fill=color, outline="")

    def _render(self) -> None:
        self.delete("all")
        width = self.winfo_width()
        height = self.winfo_height()
        if width < 8 or height < 4:
            return
        pad = 1
        y0 = pad
        y1 = height - pad
        self._pill(0, y0, width, y1, TROUGH)
        if self._value <= 0:
            return
        fill_width = max((y1 - y0), width * self._value)
        self._pill(0, y0, min(fill_width, width), y1, BAR)


class ToggleLabel(tk.Label):
    """用方块字符模拟的开关（比 ttk.Checkbutton 更贴合深色面板）。"""

    def __init__(self, parent, text: str, variable: tk.BooleanVar,
                 size: float = 9):
        super().__init__(
            parent, font=ui_font(size), bg=PANEL, fg=TEXT_DIM,
            bd=0, highlightthickness=0, cursor="hand2")
        self._text = text
        self._variable = variable
        self._variable.trace_add("write", lambda *_args: self._sync())
        self.bind("<Button-1>", self._toggle)
        self.bind("<Enter>", lambda _e: self.configure(fg=ACCENT))
        self.bind("<Leave>", lambda _e: self._sync())
        self._sync()

    def _sync(self) -> None:
        on = bool(self._variable.get())
        self.configure(text=("■  " if on else "□  ") + self._text,
                       fg=ACCENT if on else TEXT_DIM)

    def _toggle(self, _event=None) -> None:
        self._variable.set(not self._variable.get())


class MenuButton(tk.Frame):
    """游戏菜单风格的大字号按钮：文字 + 短横线，悬停时高亮。"""

    def __init__(self, parent, text: str, command, size: float = 16,
                 width: int = 340, height: int = 46,
                 color: str | None = None, accent: str | None = None,
                 bold: bool = False, underline_width: int = 104):
        super().__init__(parent, bg=PANEL, width=px(width), height=px(height))
        self.pack_propagate(False)
        self._command = command
        self._enabled = True
        self._color = color or TEXT
        self._accent = accent or ACCENT

        self.button = tk.Button(
            self, text=text, command=self._invoke,
            font=ui_font(size, "bold" if bold else "normal"),
            bg=PANEL, fg=self._color, activebackground=PANEL,
            activeforeground=self._accent, disabledforeground=TEXT_MUTED,
            relief="flat", bd=0, highlightthickness=0, cursor="hand2",
            anchor="center", padx=0, pady=0, takefocus=0,
        )
        self.button.pack(fill="both", expand=True)

        line_row = tk.Frame(self, bg=PANEL, height=px(4))
        line_row.pack(fill="x")
        self.line = tk.Frame(line_row, bg=PANEL, height=px(2), width=px(underline_width))
        self.line.pack()

        self.button.bind("<Enter>", self._hover_on)
        self.button.bind("<Leave>", self._hover_off)

    def _invoke(self) -> None:
        if self._enabled and callable(self._command):
            self._command()

    def _hover_on(self, _event=None) -> None:
        if not self._enabled:
            return
        self.button.configure(fg=self._accent)
        self.line.configure(bg=self._accent)

    def _hover_off(self, _event=None) -> None:
        if not self._enabled:
            return
        self.button.configure(fg=self._color)
        self.line.configure(bg=PANEL)

    def set_text(self, text: str) -> None:
        self.button.configure(text=text)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        self.button.configure(
            state="normal" if enabled else "disabled",
            cursor="hand2" if enabled else "arrow",
        )
        if not enabled:
            self.button.configure(fg=TEXT_MUTED)
            self.line.configure(bg=PANEL)


def solid_button(parent, text: str, command, primary: bool = False,
                 size: float = 10, width: int | None = None) -> tk.Button:
    bg = ACCENT_STRONG if primary else PANEL_HOVER
    fg = ACCENT_DARK if primary else TEXT
    button = tk.Button(
        parent, text=text, command=command,
        font=ui_font(size, "bold" if primary else "normal"),
        bg=bg, fg=fg,
        activebackground=ACCENT if primary else "#8b6d84",
        activeforeground=fg, relief="flat", bd=0, highlightthickness=0,
        cursor="hand2", padx=px(20), pady=px(7), takefocus=0,
    )
    if width is not None:
        button.configure(width=width)
    return button


def card(parent, bg: str | None = None) -> tk.Frame:
    return tk.Frame(
        parent, bg=bg or PANEL_SOFT,
        highlightthickness=1, highlightbackground=PANEL_EDGE,
    )
