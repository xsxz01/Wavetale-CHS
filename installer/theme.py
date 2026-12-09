"""安装器视觉主题：配色、字体、背景绘制、磨砂面板、控件工厂。

设计参考游戏主菜单：紫粉色天空 / 落日、居中磨砂玻璃面板（高斯模糊背景 +
深色半透明 + 圆角）、居中大标题、标题下细横线、大字号菜单项、大量留白。
背景与面板位图使用 Pillow 生成；Pillow 缺失时退回 Canvas 矢量背景。
"""

from __future__ import annotations

import math
import random
import tkinter as tk
from tkinter import font as tkfont

try:  # Pillow 只用于背景 / 磨砂面板位图；缺失时退回 Canvas 矢量绘制
    from PIL import Image, ImageDraw, ImageFilter, ImageTk
    _HAS_PIL = True
except Exception:  # noqa: BLE001 - 导入失败不应阻止安装器启动
    Image = ImageDraw = ImageFilter = ImageTk = None  # type: ignore[assignment]
    _HAS_PIL = False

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
# 位图背景 + 磨砂玻璃面板
# --------------------------------------------------------------------------

PANEL_DARK = "#3b2738"
_PANEL_ALPHA = (0.575, 0.635)   # 面板深色覆盖比例（上 / 下）
_photo_cache: dict = {}


def _lerp_rgb(a, b, t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, float(t)))
    return (int(round(a[0] + (b[0] - a[0]) * t)),
            int(round(a[1] + (b[1] - a[1]) * t)),
            int(round(a[2] + (b[2] - a[2]) * t)))


def _palette_rgb(stops, t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, float(t)))
    for index in range(len(stops) - 1):
        t0, c0 = stops[index]
        t1, c1 = stops[index + 1]
        if t <= t1:
            span = max(t1 - t0, 1e-6)
            return _lerp_rgb(_to_rgb(c0), _to_rgb(c1), (t - t0) / span)
    return _to_rgb(stops[-1][1])


def _closed_catmull(points, steps: int = 14) -> list[tuple[float, float]]:
    """把归一化控制点插值成闭合平滑曲线，近似 Canvas 的 smooth=True。"""
    verts: list[tuple[float, float]] = []
    count = len(points)
    for index in range(count):
        p0 = points[(index - 1) % count]
        p1 = points[index]
        p2 = points[(index + 1) % count]
        p3 = points[(index + 2) % count]
        for step in range(steps):
            t = step / steps
            t2 = t * t
            t3 = t2 * t
            x = 0.5 * ((2 * p1[0]) + (-p0[0] + p2[0]) * t
                       + (2 * p0[0] - 5 * p1[0] + 4 * p2[0] - p3[0]) * t2
                       + (-p0[0] + 3 * p1[0] - 3 * p2[0] + p3[0]) * t3)
            y = 0.5 * ((2 * p1[1]) + (-p0[1] + p2[1]) * t
                       + (2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1]) * t2
                       + (-p0[1] + 3 * p1[1] - 3 * p2[1] + p3[1]) * t3)
            verts.append((x, y))
    return verts


def render_background_image(width: int, height: int):
    """用 Pillow 绘制与 draw_background 相同的紫粉天空 / 落日 / 水面。"""
    if not _HAS_PIL:
        return None
    width = max(int(width), 2)
    height = max(int(height), 2)
    ss = 2
    w, h = width * ss, height * ss
    image = Image.new("RGB", (w, h))
    draw = ImageDraw.Draw(image)

    for y in range(h):
        draw.line([(0, y), (w, y)],
                  fill=_palette_rgb(SKY_STOPS, y / max(h - 1, 1)))

    for points, tint, alpha in CLOUD_SHAPES:
        smooth = _closed_catmull([(x * w, y * h) for x, y in points])
        mid_t = sum(p[1] for p in points) / len(points)
        base = _palette_rgb(SKY_STOPS, max(0.0, min(1.0, mid_t)))
        draw.polygon(smooth, fill=_lerp_rgb(base, _to_rgb(tint), alpha))

    horizon = int(h * 0.745)
    sun_r = min(w, h) * 0.105
    sun_x = w * 0.175
    sun_y = horizon - h * 0.004

    glow_base = _palette_rgb(SKY_STOPS, 0.72)
    sun_rgb = _to_rgb(SUN)
    for index in range(11, 0, -1):
        k = 1.0 + index * 0.08
        alpha = 0.03 + 0.035 * (11 - index)
        draw.ellipse([sun_x - sun_r * k, sun_y - sun_r * k,
                      sun_x + sun_r * k, sun_y + sun_r * k],
                     fill=_lerp_rgb(glow_base, sun_rgb, alpha))
    draw.ellipse([sun_x - sun_r, sun_y - sun_r,
                  sun_x + sun_r, sun_y + sun_r], fill=SUN)

    water_h = max(h - horizon, 2)
    wbands = max(40, int(water_h / 4))
    for index in range(wbands):
        t = index / max(wbands - 1, 1)
        y0 = horizon + int(index * water_h / wbands)
        y1 = horizon + int((index + 1) * water_h / wbands) + 1
        draw.rectangle([0, y0, w, y1], fill=_palette_rgb(WATER_STOPS, t))

    for index in range(12):
        t = index / 12.0
        y = horizon + t * water_h * 0.9
        half = water_h * 0.018
        rw = sun_r * (1.3 - t * 0.9)
        color = _lerp_rgb(_palette_rgb(WATER_STOPS, t * 0.9), sun_rgb,
                          0.55 - t * 0.45)
        draw.ellipse([sun_x - rw, y - half, sun_x + rw, y + half], fill=color)

    rng = random.Random(20261209)
    for _ in range(52):
        t = rng.uniform(0.03, 0.98)
        y = horizon + t * water_h
        length = rng.uniform(0.02, 0.13) * w
        x = rng.uniform(-0.02 * w, w - length)
        color = _lerp_rgb(
            _palette_rgb(WATER_STOPS, t), _to_rgb("#ffe6ee"),
            rng.uniform(0.12, 0.38) * (1 - t * 0.55))
        draw.line([(x, y), (x + length, y)], fill=color, width=ss)

    for t, amp, alpha in ((0.10, 0.010, 0.30), (0.26, 0.014, 0.22),
                          (0.46, 0.018, 0.16), (0.70, 0.022, 0.12)):
        y = horizon + t * water_h
        top: list[tuple[float, float]] = []
        bottom: list[tuple[float, float]] = []
        steps = 10
        for index in range(steps + 1):
            x = w * index / steps
            offset = math.sin(index * 0.9 + t * 8) * water_h * amp
            top.append((x, y + offset))
        for index in range(steps, -1, -1):
            x = w * index / steps
            offset = math.sin(index * 0.9 + t * 8) * water_h * amp
            bottom.append((x, y + offset + water_h * 0.022))
        color = _lerp_rgb(_palette_rgb(WATER_STOPS, t),
                          _to_rgb("#ffdbe6"), alpha)
        draw.polygon(top + bottom, fill=color)

    return image.resize((width, height), Image.Resampling.LANCZOS)


def build_chrome(root: tk.Misc, width: int, height: int,
                 panel_box: tuple[int, int, int, int]):
    """生成整窗背景图 + 含阴影/描边的磨砂面板覆盖图。

    返回 (bg_photo, chrome_photo)；Pillow 不可用时返回 (None, None)。
    """
    width = max(int(width), 2)
    height = max(int(height), 2)
    panel_box = tuple(int(v) for v in panel_box)
    key = (width, height, panel_box)
    if key in _photo_cache:
        return _photo_cache[key]
    if not _HAS_PIL:
        return None, None

    scale = float(_state.get("scale", 1.0))
    x0, y0, pw, ph = panel_box
    pw = max(pw, 2)
    ph = max(ph, 2)

    bg = render_background_image(width, height)
    crop = bg.crop((x0, y0, x0 + pw, y0 + ph)).convert("RGB")

    # 1) 高斯模糊：让面板透出背景的紫粉色块 / 光晕
    blur_radius = max(12, int(round(pw * 0.030)))
    blurred = crop.filter(ImageFilter.GaussianBlur(blur_radius))

    # 2) 叠加深色半透明（上浅下深，约 57%–64%）
    dark = Image.new("RGB", crop.size, _to_rgb(PANEL_DARK))
    alpha = Image.new("L", (1, ph))
    alpha_px = alpha.load()
    for y in range(ph):
        t = y / max(ph - 1, 1)
        level = _PANEL_ALPHA[0] + (_PANEL_ALPHA[1] - _PANEL_ALPHA[0]) * t
        alpha_px[0, y] = int(round(255 * level))
    glass = Image.composite(dark, blurred, alpha.resize((pw, ph)))

    # 3) 顶部柔和反光
    glass = glass.convert("RGBA")
    sheen = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
    ImageDraw.Draw(sheen).ellipse(
        [-pw * 0.35, -ph * 0.95, pw * 1.15, ph * 0.40],
        fill=(255, 236, 248, 20))
    glass = Image.alpha_composite(glass, sheen)

    # 4) 圆角裁切（4 倍超采样抗锯齿）
    radius = max(8, int(round(min(pw, ph) * 0.022)))
    ss = 4
    mask = Image.new("L", (pw * ss, ph * ss), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, pw * ss - 1, ph * ss - 1], radius=radius * ss, fill=255)
    glass.putalpha(mask.resize((pw, ph), Image.Resampling.LANCZOS))

    # 5) 1px 高光描边
    border = max(1, int(round(scale)))
    ImageDraw.Draw(glass).rounded_rectangle(
        [0, 0, pw - 1, ph - 1], radius=radius,
        outline=(255, 240, 250, 88), width=border)

    # 6) 轻微投影 + 合成到整窗
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    shadow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    offset = max(4, int(round(7 * scale)))
    ImageDraw.Draw(shadow).rounded_rectangle(
        [x0 - 2, y0 + offset, x0 + pw + 2, y0 + ph + offset + 2],
        radius=radius + 2, fill=(26, 11, 24, 150))
    shadow = shadow.filter(
        ImageFilter.GaussianBlur(max(6, int(round(11 * scale)))))
    overlay.alpha_composite(shadow)
    overlay.alpha_composite(glass, (x0, y0))

    bg_photo = ImageTk.PhotoImage(bg, master=root)
    chrome_photo = ImageTk.PhotoImage(overlay, master=root)
    if len(_photo_cache) > 4:
        _photo_cache.clear()
    _photo_cache[key] = (bg_photo, chrome_photo)
    return bg_photo, chrome_photo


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


class CanvasMenuButton:
    """直接绘制在 Canvas 上的菜单项：文字 + 悬停短横线，天然透明。"""

    _seq = 0

    def __init__(self, canvas: tk.Canvas, text: str, x: float, y: float,
                 command, size: float = 16, bold: bool = False,
                 underline_width: int = 104, color: str | None = None,
                 accent: str | None = None):
        CanvasMenuButton._seq += 1
        self.canvas = canvas
        self.tag = f"cbtn{CanvasMenuButton._seq}"
        self._command = command
        self._enabled = True
        self._color = color or TEXT
        self._accent = accent or ACCENT
        self._underline = px(underline_width)
        self._tags = ("page", self.tag)
        self.text_id = canvas.create_text(
            x, y, text=text,
            font=ui_font(size, "bold" if bold else "normal"),
            fill=self._color, tags=self._tags)
        self.line_id = canvas.create_line(
            x - self._underline / 2, y + px(size * 0.82),
            x + self._underline / 2, y + px(size * 0.82),
            fill=self._accent, width=max(1, px(1.4)),
            state="hidden", tags=self._tags)
        canvas.tag_bind(self.tag, "<Button-1>", self._invoke)
        canvas.tag_bind(self.tag, "<Enter>", self._hover_on)
        canvas.tag_bind(self.tag, "<Leave>", self._hover_off)

    def _invoke(self, _event=None) -> None:
        if self._enabled and callable(self._command):
            self._command()

    def _hover_on(self, _event=None) -> None:
        if not self._enabled:
            return
        self.canvas.itemconfigure(self.text_id, fill=self._accent)
        self.canvas.itemconfigure(self.line_id, state="normal")

    def _hover_off(self, _event=None) -> None:
        if not self._enabled:
            return
        self.canvas.itemconfigure(self.text_id, fill=self._color)
        self.canvas.itemconfigure(self.line_id, state="hidden")

    def set_text(self, text: str) -> None:
        self.canvas.itemconfigure(self.text_id, text=text)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        if not enabled:
            self.canvas.itemconfigure(self.text_id, fill=TEXT_MUTED)
            self.canvas.itemconfigure(self.line_id, state="hidden")
        else:
            self.canvas.itemconfigure(self.text_id, fill=self._color)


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
