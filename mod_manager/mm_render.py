"""Wavetale Mod 管理器 —— 游戏菜单风格界面渲染器（纯 PIL，无 Tkinter 依赖）。

* 背景是程序生成的紫 / 粉落日海面（不使用任何游戏美术资源）。
* 居中的磨砂玻璃面板：背景高斯模糊 + 深色半透明 + 圆角裁切；两侧保留画面。
* 所有页面渲染成一张 PIL 图片，同时返回可点击区域列表；
  Tkinter 只负责显示图片、处理鼠标 / 键盘和进度刷新。
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

# --------------------------------------------------------------------------
# 调色板 / 布局
# --------------------------------------------------------------------------

TEXT = (253, 244, 251)
TEXT_DIM = (225, 205, 222)
TEXT_FAINT = (198, 174, 194)
TEXT_MUTED = (168, 144, 166)
ACCENT = (247, 168, 211)
ACCENT_BRIGHT = (255, 205, 232)
ACCENT_DEEP = (226, 118, 180)
GREEN = (152, 232, 184)
WARN = (255, 207, 146)
DANGER = (255, 158, 171)

# 面板水平居中：宽 604，左右各留 198 的背景；垂直保持 39..641。
PANEL_X0, PANEL_Y0, PANEL_X1, PANEL_Y1 = 198, 39, 802, 641
PANEL_RADIUS = 24                   # 面板圆角（逻辑像素）
PANEL_BLUR = 26                     # 磨砂玻璃高斯模糊半径（逻辑像素）
PANEL_TINT = (28, 16, 36, 164)      # 深紫黑半透明叠加（约 64%）
CX = (PANEL_X0 + PANEL_X1) / 2      # 500
CL = PANEL_X0 + 42                  # 240，内容左边界
CR = PANEL_X1 - 42                  # 760，内容右边界

FONT_DIR = Path(r"C:\Windows\Fonts")
_FONT_CACHE: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}
_FONT_CANDIDATES: dict[str, list[tuple[str, int]]] = {
    "ui": [("msyh.ttc", 0), ("msyh.ttf", 0), ("arial.ttf", 0)],
    "ui_bold": [("msyhbd.ttc", 0), ("msyh.ttc", 0), ("arialbd.ttf", 0)],
    "ui_light": [("msyhl.ttc", 0), ("msyh.ttc", 0)],
    "latin": [("segoeui.ttf", 0), ("arial.ttf", 0)],
    "latin_light": [("segoeuil.ttf", 0), ("segoeuisl.ttf", 0), ("segoeui.ttf", 0)],
    "latin_semibold": [("seguisb.ttf", 0), ("segoeui.ttf", 0)],
}


# --------------------------------------------------------------------------
# 主题 / 字体
# --------------------------------------------------------------------------

@dataclass
class Theme:
    scale: float = 1.0

    def __post_init__(self) -> None:
        self.scale = float(self.scale) or 1.0
        self.W = self.px(1000)
        self.H = self.px(680)
        self._fonts: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}

    def px(self, value: float) -> int:
        return int(round(float(value) * self.scale))

    def box(self, x0, y0, x1, y1) -> tuple[int, int, int, int]:
        return (self.px(x0), self.px(y0), self.px(x1), self.px(y1))

    def font(self, kind: str, size: float) -> ImageFont.FreeTypeFont:
        pixel = max(7, int(round(float(size) * self.scale)))
        key = (kind, pixel)
        cached = _FONT_CACHE.get(key) or self._fonts.get(key)
        if cached is not None:
            self._fonts[key] = cached
            return cached
        font = None
        for name, index in _FONT_CANDIDATES.get(kind, _FONT_CANDIDATES["ui"]):
            path = FONT_DIR / name
            if not path.is_file():
                continue
            try:
                font = ImageFont.truetype(str(path), pixel, index=index)
                break
            except OSError:
                continue
        if font is None:
            font = ImageFont.load_default()
        self._fonts[key] = font
        _FONT_CACHE[key] = font
        return font


# --------------------------------------------------------------------------
# 区域 / 视图
# --------------------------------------------------------------------------

@dataclass
class Region:
    id: str
    box: tuple[int, int, int, int]
    cursor: str = "hand"

    def contains(self, x: int, y: int) -> bool:
        x0, y0, x1, y1 = self.box
        return x0 <= x <= x1 and y0 <= y <= y1


@dataclass
class View:
    page: str = "main"
    game: object | None = None            # mm_core.GameState
    payload_ready: bool = False
    payload_version: str = ""
    payload_error: str = ""
    mods: list = field(default_factory=list)
    active_key: str | None = None
    mod_page: int = 0
    backups: list = field(default_factory=list)
    backup_page: int = 0
    hover: str | None = None
    busy: bool = False
    progress: float = 0.0
    progress_label: str = ""
    busy_log: list[str] = field(default_factory=list)
    modal: dict | None = None
    status: str = ""
    keep_backup: bool = True
    launch_args: str = ""
    mods_dir: str = ""
    log_path: str = ""
    app_version: str = "1.2.0"
    scale: float = 1.0


# --------------------------------------------------------------------------
# 低层绘制
# --------------------------------------------------------------------------

def _alpha(color, alpha: int):
    return (color[0], color[1], color[2], max(0, min(255, int(alpha))))


def draw_text(draw: ImageDraw.ImageDraw, theme: Theme, xy, text: str, *,
              kind: str = "ui", size: float = 12, fill=TEXT,
              anchor: str = "lt", shadow: bool = False) -> None:
    font = theme.font(kind, size)
    x, y = theme.px(xy[0]), theme.px(xy[1])
    if shadow:
        offset = max(1, theme.px(1.5))
        draw.text((x, y + offset), text, font=font,
                  fill=(16, 8, 18, 130), anchor=anchor)
    draw.text((x, y), text, font=font, fill=fill, anchor=anchor)


def text_width(theme: Theme, text: str, kind: str, size: float) -> int:
    """返回逻辑像素宽度（供布局使用；字体本身按 DPI 缩放）。"""
    return int(round(theme.font(kind, size).getlength(text) / theme.scale))


def text_height(theme: Theme, kind: str, size: float) -> int:
    font = theme.font(kind, size)
    bbox = font.getbbox("汉Ag")
    return int(round((bbox[3] - bbox[1]) / theme.scale))


def fit_text(theme: Theme, text: str, kind: str, size: float, max_width: int) -> str:
    text = str(text or "")
    font = theme.font(kind, size)
    max_width = max(20, int(theme.px(max_width)))
    if font.getlength(text) <= max_width:
        return text
    ellipsis = "…"
    ell_width = font.getlength(ellipsis)
    low, high = 0, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        if font.getlength(text[:middle]) + ell_width <= max_width:
            low = middle
        else:
            high = middle - 1
    return text[:low] + ellipsis


def draw_spaced_text(draw: ImageDraw.ImageDraw, theme: Theme, xy, text: str, *,
                     kind: str = "ui", size: float = 12, fill=TEXT,
                     spacing: float = 3.0, anchor: str = "lt",
                     shadow: bool = False) -> int:
    font = theme.font(kind, size)
    gap = theme.px(spacing)
    widths = [font.getlength(ch) for ch in text]
    total = int(sum(widths) + gap * max(0, len(text) - 1))
    x = theme.px(xy[0])
    y = theme.px(xy[1])
    if anchor[0] == "m":
        x -= total // 2
    elif anchor[0] == "r":
        x -= total
    if anchor[1] == "m":
        y -= theme.px(text_height(theme, kind, size)) // 2
    elif anchor[1] == "b":
        y -= theme.px(text_height(theme, kind, size))
    cursor = x
    for ch, width in zip(text, widths):
        if shadow:
            draw.text((cursor, y + max(1, theme.px(2))), ch, font=font,
                      fill=(16, 8, 18, 120), anchor="lt")
        draw.text((cursor, y), ch, font=font, fill=fill, anchor="lt")
        cursor += int(round(width)) + gap
    return total


def draw_gradient_line(layer: Image.Image, theme: Theme, x0: float, x1: float,
                       y: float, color=ACCENT, alpha: int = 150,
                       thickness: float = 1.0) -> None:
    draw = ImageDraw.Draw(layer)
    px0, px1 = theme.px(x0), theme.px(x1)
    py = theme.px(y)
    height = max(1, theme.px(thickness))
    width = max(1, px1 - px0)
    for offset in range(width):
        ratio = offset / max(1, width - 1)
        strength = math.sin(math.pi * ratio) ** 0.7
        draw.line([(px0 + offset, py), (px0 + offset, py + height)],
                  fill=_alpha(color, int(alpha * strength)))
    mid = (px0 + px1) // 2
    draw.line([(mid - width // 8, py), (mid + width // 8, py)],
              fill=_alpha((255, 245, 252), min(255, alpha + 40)))


def draw_card(layer: Image.Image, theme: Theme, box, *,
              fill=(255, 255, 255, 14), radius: float = 14,
              border=None, width: float = 1.0) -> None:
    draw = ImageDraw.Draw(layer)
    rect = theme.box(*box)
    px_radius = theme.px(radius)
    draw.rounded_rectangle(rect, radius=px_radius, fill=fill)
    if border is not None:
        draw.rounded_rectangle(rect, radius=px_radius, outline=border,
                               width=max(1, theme.px(width)))


def _soft_shape(layer: Image.Image, rect, radius: int, fill,
                outline=None, width: int = 1) -> None:
    """在独立小图层上画半透明形状，避免直接写入 alpha 造成“挖洞”。"""
    width_px = max(1, int(rect[2] - rect[0]))
    height_px = max(1, int(rect[3] - rect[1]))
    patch = Image.new("RGBA", (width_px, height_px), (0, 0, 0, 0))
    ImageDraw.Draw(patch).rounded_rectangle(
        [0, 0, width_px - 1, height_px - 1], radius=radius,
        fill=fill, outline=outline, width=width)
    layer.alpha_composite(patch, (int(rect[0]), int(rect[1])))


def draw_chip(layer: Image.Image, theme: Theme, box, label: str, *,
              color=GREEN, fill=None, size: float = 10,
              hover: bool = False) -> None:
    draw = ImageDraw.Draw(layer)
    rect = theme.box(*box)
    if fill is None:
        fill = _alpha(color, 42 if hover else 30)
    _soft_shape(layer, rect, (rect[3] - rect[1]) // 2, fill)
    draw.text(((rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2 - theme.px(1)),
              label, font=theme.font("ui", size), fill=color, anchor="mm")


def draw_button(layer: Image.Image, theme: Theme, box, label: str, *,
                primary: bool = False, danger: bool = False,
                hover: bool = False, size: float = 11,
                disabled: bool = False) -> None:
    draw = ImageDraw.Draw(layer)
    rect = theme.box(*box)
    radius = (rect[3] - rect[1]) // 2
    if primary:
        if disabled:
            fill = (116, 92, 112, 130)
            text_fill = (206, 186, 202, 180)
        else:
            fill = _alpha((255, 197, 228) if hover else (247, 168, 211), 245)
            text_fill = (47, 21, 41, 255)
        if hover and not disabled:
            glow = Image.new("RGBA", layer.size, (0, 0, 0, 0))
            ImageDraw.Draw(glow).rounded_rectangle(
                [rect[0] - theme.px(3), rect[1] - theme.px(3),
                 rect[2] + theme.px(3), rect[3] + theme.px(3)],
                radius=radius + theme.px(3), fill=_alpha((247, 168, 211), 44))
            layer.alpha_composite(glow)
    else:
        fill = _alpha((255, 255, 255), 32 if hover else 17)
        text_fill = _alpha(DANGER if danger else TEXT, 235)
        if disabled:
            text_fill = (158, 138, 156, 170)
    _soft_shape(layer, rect, radius, fill,
                outline=_alpha((255, 240, 250), 28) if not primary else None,
                width=max(1, theme.px(1)))
    draw.text(((rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2 - theme.px(1)),
              label, font=theme.font("ui", size), fill=text_fill, anchor="mm")


def draw_dot(layer: Image.Image, theme: Theme, x: float, y: float,
             color=GREEN, radius: float = 3.4) -> None:
    draw = ImageDraw.Draw(layer)
    cx, cy = theme.px(x), theme.px(y)
    r = theme.px(radius)
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=_alpha(color, 235))


# --------------------------------------------------------------------------
# 背景（遮罩合成，避免 RGBA 模糊产生灰边）
# --------------------------------------------------------------------------

def _vgrad(width: int, height: int,
           stops: list[tuple[float, tuple[int, int, int]]]) -> Image.Image:
    base = Image.new("RGB", (1, height))
    pixels = base.load()
    for y in range(height):
        ratio = y / max(1, height - 1)
        left, right = stops[0], stops[-1]
        for index in range(len(stops) - 1):
            if stops[index][0] <= ratio <= stops[index + 1][0]:
                left, right = stops[index], stops[index + 1]
                break
        span = max(1e-6, right[0] - left[0])
        blend = min(1.0, max(0.0, (ratio - left[0]) / span))
        pixels[0, y] = tuple(int(left[1][i] + (right[1][i] - left[1][i]) * blend)
                             for i in range(3))
    return base.resize((width, height), Image.BILINEAR)


def _color_layer(size, color, mask: Image.Image) -> Image.Image:
    layer = Image.new("RGBA", size, (color[0], color[1], color[2], 0))
    layer.putalpha(mask)
    return layer


def _radial_mask(size, center, radius, alpha, squash=1.0, steps=40,
                 blur_factor=0.18) -> Image.Image:
    mask = Image.new("L", size, 0)
    draw = ImageDraw.Draw(mask)
    for step in range(steps, 0, -1):
        ratio = step / steps
        spread = radius * (0.12 + 0.88 * ratio)
        value = int(alpha * (1 - ratio) ** 1.35)
        draw.ellipse([center[0] - spread, center[1] - spread * squash,
                      center[0] + spread, center[1] + spread * squash],
                     fill=value)
    return mask.filter(ImageFilter.GaussianBlur(radius * blur_factor))


@lru_cache(maxsize=6)
def background(width: int, height: int) -> Image.Image:
    """生成紫 / 粉落日海面（固定种子，画面稳定）。"""
    scale = width / 1000.0
    horizon = int(height * 0.775)
    # 落日放在左侧背景带内，避免被居中面板完全遮住
    sun = (int(width * 0.115), int(height * 0.70))
    radius = int(width * 0.072)

    sky = _vgrad(width, horizon, [
        (0.00, (255, 210, 233)), (0.18, (252, 188, 219)),
        (0.42, (243, 161, 202)), (0.64, (225, 133, 186)),
        (0.84, (193, 103, 163)), (1.00, (158, 78, 139)),
    ])
    water = _vgrad(width, height - horizon, [
        (0.00, (158, 96, 142)), (0.10, (126, 68, 117)),
        (0.35, (88, 46, 94)), (0.65, (60, 32, 69)),
        (1.00, (32, 18, 43)),
    ])
    image = Image.new("RGB", (width, height))
    image.paste(sky, (0, 0))
    image.paste(water, (0, horizon))
    image = image.convert("RGBA")

    for center, r, color, alpha, squash in [
        ((0.86 * width, 0.06 * height), 560 * scale, (255, 199, 226), 60, 0.8),
        ((0.10 * width, 0.30 * height), 460 * scale, (255, 176, 210), 42, 0.9),
        ((0.55 * width, 0.52 * height), 520 * scale, (204, 111, 170), 40, 0.7),
        ((0.20 * width, 0.72 * height), 380 * scale, (255, 226, 183), 66, 0.75),
        ((0.90 * width, 0.92 * height), 500 * scale, (61, 26, 68), 60, 0.8),
        # 面板后方的柔和色块 / 光晕：经磨砂玻璃后成为可见的色彩层次
        ((0.74 * width, 0.30 * height), 300 * scale, (255, 192, 224), 54, 0.85),
        ((0.68 * width, 0.80 * height), 280 * scale, (255, 196, 148), 50, 0.6),
        ((0.30 * width, 0.50 * height), 240 * scale, (233, 132, 196), 38, 0.9),
        ((0.63 * width, 0.24 * height), 260 * scale, (255, 204, 230), 62, 0.8),
        ((0.77 * width, 0.73 * height), 300 * scale, (255, 202, 158), 58, 0.55),
    ]:
        image = Image.alpha_composite(
            image, _color_layer((width, height), color,
                                _radial_mask((width, height), center, r, alpha, squash)))

    # 柔和的对角云带
    bands = [
        (-100, 20, 640, 96, -12, (255, 235, 245), 34),
        (30, 170, 540, 110, -9, (198, 112, 166), 30),
        (60, 300, 620, 92, -7, (255, 205, 226), 26),
        (-120, -60, 900, 140, -16, (255, 222, 238), 26),
        (200, 30, 1000, 130, -14, (255, 190, 220), 24),
        (320, 130, 900, 120, -12, (255, 210, 230), 22),
    ]
    for x, y, length, thick, angle, color, alpha in bands:
        mask = Image.new("L", (int(length + 120), int(thick + 120)), 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            [60, 60, 60 + length, 60 + thick], radius=int(thick / 2), fill=alpha)
        mask = mask.filter(ImageFilter.GaussianBlur(30 * scale))
        band = _color_layer(mask.size, color, mask)
        band = band.rotate(angle, expand=True, resample=Image.BICUBIC)
        image.alpha_composite(band, (int(x * scale), int(y * scale)))

    # 太阳光晕 / 本体
    for r, alpha, squash in [(380, 34, 0.85), (250, 52, 0.9), (150, 92, 0.95)]:
        mask = _radial_mask((width, height), sun, r * scale, alpha, squash)
        image = Image.alpha_composite(
            image, _color_layer((width, height), (255, 226, 168), mask))
    for r, color, blur in [
        (radius * 1.02, (255, 243, 202), 6),
        (radius * 0.78, (255, 251, 228), 3),
    ]:
        mask = Image.new("L", (width, height), 0)
        ImageDraw.Draw(mask).ellipse(
            [sun[0] - r, sun[1] - r * 0.96,
             sun[0] + r, sun[1] + r * 0.96], fill=255)
        mask = mask.filter(ImageFilter.GaussianBlur(blur * scale))
        image = Image.alpha_composite(image, _color_layer((width, height), color, mask))

    # 地平线暖光
    mask = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(mask)
    for step in range(14, 0, -1):
        ratio = step / 14
        draw.ellipse([sun[0] - 560 * scale * (0.55 + ratio),
                      horizon - 34 * scale * (0.4 + ratio),
                      sun[0] + 560 * scale * (0.55 + ratio),
                      horizon + 34 * scale * (0.4 + ratio)],
                     fill=int(3 + (1 - ratio) * 9))
    mask = mask.filter(ImageFilter.GaussianBlur(14 * scale))
    image = Image.alpha_composite(
        image, _color_layer((width, height), (255, 231, 204), mask))

    # 水面倒影
    mask = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(mask)
    random.seed(991)
    for index in range(52):
        ratio = index / 51
        y = horizon + 1 + ratio * (height - horizon - 2)
        half = radius * (0.5 + ratio * 1.15) + random.uniform(0, 28) * scale
        value = int(88 * (1 - ratio) ** 1.35 + 6)
        h = (1.0 + ratio * 2.8) * scale
        draw.ellipse([sun[0] - half, y - h, sun[0] + half, y + h], fill=value)
    mask = mask.filter(ImageFilter.GaussianBlur(1.4 * scale))
    image = Image.alpha_composite(
        image, _color_layer((width, height), (255, 226, 192), mask))

    # 波纹
    mask = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(mask)
    for index in range(16):
        ratio = index / 15
        y0 = horizon + (8 + ratio * (height - horizon - 14)) * scale
        amp = (1.0 + ratio * 3.2) * scale
        value = int(26 - ratio * 12) if ratio < 0.55 else int(24 - ratio * 10)
        points = [(x, y0 + math.sin(x / (68 * scale) + index) * amp)
                  for x in range(0, width + 8, max(4, int(8 * scale)))]
        draw.line(points, fill=max(0, value),
                  width=max(1, int((1 if ratio < 0.6 else 2) * scale)), joint="curve")
    mask = mask.filter(ImageFilter.GaussianBlur(1.0 * scale))
    image = Image.alpha_composite(
        image, _color_layer((width, height), (255, 214, 218), mask))

    # 深色涌浪
    mask = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(mask)
    for index in range(4):
        y0 = height - (44 + index * 18) * scale
        points = [(x, y0 + math.sin(x / (58 * scale) + index * 1.7) * (8 + index * 4) * scale)
                  for x in range(0, width + 8, max(4, int(6 * scale)))]
        draw.line(points, fill=30 + index * 4,
                  width=max(2, int((10 + index * 6) * scale)), joint="curve")
    mask = mask.filter(ImageFilter.GaussianBlur(7 * scale))
    image = Image.alpha_composite(
        image, _color_layer((width, height), (42, 23, 56), mask))

    # 暗角
    mask = Image.radial_gradient("L").resize((width, height), Image.BILINEAR)
    mask = mask.point(lambda value: int((value / 255) ** 1.7 * 96))
    image = Image.alpha_composite(
        image, _color_layer((width, height), (28, 11, 34), mask))

    # 颗粒
    noise = Image.effect_noise((width, height), 8).convert("L")
    noise = noise.point(lambda value: 9 if value > 128 else 0)
    image = Image.alpha_composite(
        image, _color_layer((width, height), (255, 245, 250), noise))

    return image.convert("RGB")


# --------------------------------------------------------------------------
# 面板 / 页头 / 页脚
# --------------------------------------------------------------------------

def _draw_panel(layer: Image.Image, theme: Theme, backdrop: Image.Image) -> None:
    """磨砂玻璃面板：取背景对应区域 → 高斯模糊 → 深色半透明 → 圆角裁切。"""
    width, height = layer.size
    box = theme.box(PANEL_X0, PANEL_Y0, PANEL_X1, PANEL_Y1)
    radius = theme.px(PANEL_RADIUS)

    shadow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle(
        [box[0] + theme.px(2), box[1] + theme.px(10),
         box[2] + theme.px(2), box[3] + theme.px(10)],
        radius=radius, fill=(16, 5, 22, 150))
    shadow = shadow.filter(ImageFilter.GaussianBlur(theme.px(22)))
    layer.alpha_composite(shadow)

    # 从完整背景中裁出面板区域（多留一圈模糊半径，避免边缘被拉黑）
    blur = max(6, theme.px(PANEL_BLUR))
    pad = blur * 2
    src_box = (max(0, box[0] - pad), max(0, box[1] - pad),
               min(width, box[2] + pad), min(height, box[3] + pad))
    patch = backdrop.crop(src_box).convert("RGBA")
    patch = patch.filter(ImageFilter.GaussianBlur(blur))
    # 深色半透明叠加：保留背景色块 / 光晕，同时压暗保证文字可读
    patch = Image.alpha_composite(
        patch, Image.new("RGBA", patch.size, PANEL_TINT))
    patch = patch.crop((box[0] - src_box[0], box[1] - src_box[1],
                        box[2] - src_box[0], box[3] - src_box[1]))

    mask = Image.new("L", patch.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, patch.size[0] - 1, patch.size[1] - 1], radius=radius, fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(max(0.3, theme.px(0.6))))
    layer.paste(patch, (box[0], box[1]), mask)

    draw = ImageDraw.Draw(layer)
    draw.rounded_rectangle(box, radius=radius,
                           outline=(255, 226, 244, 52),
                           width=max(1, theme.px(1)))


def _draw_header(layer: Image.Image, theme: Theme, title: str, subtitle: str,
                 *, back: bool = True, status: str = "") -> list[Region]:
    regions: list[Region] = []
    draw = ImageDraw.Draw(layer)
    if back:
        draw_text(draw, theme, (CL - 18, 73), "‹  返回", kind="ui", size=11.5,
                  fill=TEXT_DIM)
        regions.append(Region("back", theme.box(CL - 28, 63, CL + 46, 95)))
    draw_text(draw, theme, (CX, 60), title, kind="ui", size=27.5,
              fill=TEXT, anchor="mt", shadow=True)
    draw_gradient_line(layer, theme, CX - 62, CX + 62, 110, color=ACCENT,
                       alpha=205, thickness=1.2)
    line = status or subtitle
    color = ACCENT_BRIGHT if status else TEXT_FAINT
    draw_text(draw, theme, (CX, 122), fit_text(theme, line, "ui", 10.2, 520),
              kind="ui", size=10.2, fill=color, anchor="mt")
    return regions


def _draw_footer(layer: Image.Image, theme: Theme, view: View) -> None:
    draw = ImageDraw.Draw(layer)
    draw_text(draw, theme, (CL - 18, 610), "Wavetale Mod 管理器",
              kind="ui", size=9, fill=(192, 168, 187))
    draw_text(draw, theme, (CR, 610), f"v{view.app_version}", kind="latin",
              size=9.5, fill=(192, 168, 187), anchor="rt")


# --------------------------------------------------------------------------
# 主页
# --------------------------------------------------------------------------

def _page_main(image: Image.Image, theme: Theme, view: View) -> list[Region]:
    layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
    regions: list[Region] = []
    draw = ImageDraw.Draw(layer)

    draw_spaced_text(draw, theme, (CX, 76), "Wavetale", kind="latin_light",
                     size=53, fill=(255, 250, 253), spacing=3.0,
                     anchor="mt", shadow=True)
    draw_spaced_text(draw, theme, (CX, 150), "MOD 管理器", kind="ui",
                     size=12, fill=(233, 205, 226), spacing=7.5, anchor="mt")
    draw_gradient_line(layer, theme, CX - 96, CX + 96, 184,
                       color=(255, 224, 240), alpha=135, thickness=1.0)

    game = view.game
    installed = bool(getattr(game, "installed", False))
    valid = bool(getattr(game, "valid", False))
    if installed:
        status = f"已安装 {getattr(game, 'name', '')} v{getattr(game, 'version', '')}"
        color = GREEN
    elif valid:
        status = "原版 · 未启用 Mod"
        color = (206, 186, 204)
    elif getattr(game, "path", ""):
        status = "游戏目录无效，请重新选择"
        color = WARN
    else:
        status = "未检测到游戏目录"
        color = WARN
    status_text = fit_text(theme, status, "ui", 13, 480)
    width = text_width(theme, status_text, "ui", 13)
    start = CX - (width + 16) / 2
    draw_dot(layer, theme, start, 226, color=color)
    draw_text(draw, theme, (start + 12, 218), status_text, kind="ui", size=13,
              fill=(240, 226, 238))

    path = str(getattr(game, "path", "") or "尚未选择游戏目录")
    path = fit_text(theme, path, "ui", 9.6, 500)
    draw_text(draw, theme, (CX, 244), path, kind="ui", size=9.6,
              fill=(180, 154, 178), anchor="mt")
    if valid:
        regions.append(Region("action:open_game_path", theme.box(CX - 180, 238, CX + 180, 264)))

    # 主页也提供检测 / 更换目录（与设置页同一动作）
    link_y = 266
    labels = [("自动检测", "home:detect"), ("选择目录…", "home:browse")]
    widths = [text_width(theme, label, "ui", 9.4) for label, _ in labels]
    gap = 18
    total = sum(widths) + gap * 2 + text_width(theme, "·", "ui", 9.4)
    x = CX - total / 2
    for index, ((label, action), width) in enumerate(zip(labels, widths)):
        hover = view.hover == action
        draw_text(draw, theme, (x, link_y), label, kind="ui", size=9.4,
                  fill=ACCENT_BRIGHT if hover else (168, 142, 164))
        regions.append(Region(action, theme.box(x - 6, link_y - 4, x + width + 6,
                                                link_y + 18)))
        x += width + gap / 2
        if index == 0:
            draw_text(draw, theme, (x, link_y - 1), "·", kind="ui", size=9.4,
                      fill=(130, 106, 128), anchor="mt")
            x += gap / 2 + text_width(theme, "·", "ui", 9.4)

    items = [
        ("管理 Mod", "nav:mods"),
        ("备份与恢复", "nav:backups"),
        ("启动游戏", "action:launch"),
        ("打开游戏目录", "action:open_game"),
    ]
    top, step = 304, 63
    for index, (label, action) in enumerate(items):
        y = top + index * step
        hover = view.hover == action
        draw_text(draw, theme, (CX, y), label, kind="ui", size=23.5,
                  fill=ACCENT_BRIGHT if hover else TEXT, anchor="mt", shadow=True)
        if hover:
            draw_gradient_line(layer, theme, CX - 55, CX + 55, y + 38,
                               color=ACCENT, alpha=210, thickness=1.2)
        regions.append(Region(action, theme.box(CX - 165, y - 8, CX + 165, y + 38)))

    link_y = 564
    left, right = "设置与关于", "退出"
    left_w = text_width(theme, left, "ui", 11)
    right_w = text_width(theme, right, "ui", 11)
    gap = 26
    total = left_w + gap * 2 + right_w
    x = CX - total / 2
    for label, action, width in ((left, "nav:settings", left_w),
                                 (right, "action:quit", right_w)):
        hover = view.hover == action
        draw_text(draw, theme, (x, link_y), label, kind="ui", size=11,
                  fill=ACCENT_BRIGHT if hover else TEXT_DIM)
        regions.append(Region(action, theme.box(x - 8, link_y - 6,
                                                x + width + 8, link_y + 24)))
        if action == "nav:settings":
            draw_text(draw, theme, (x + width + gap / 2, link_y - 1), "·",
                      kind="ui", size=11, fill=TEXT_MUTED, anchor="mt")
        x += width + gap * 2

    _draw_footer(layer, theme, view)
    image.alpha_composite(layer)
    return regions


# --------------------------------------------------------------------------
# Mod 列表页
# --------------------------------------------------------------------------

def _page_mods(image: Image.Image, theme: Theme, view: View) -> list[Region]:
    regions: list[Region] = []
    layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)

    verified = sum(1 for mod in view.mods if getattr(mod, "valid", False))
    subtitle = f"共 {len(view.mods)} 个 Mod · 可安装 {verified} 个 · 同一时间启用一个"
    regions.extend(_draw_header(layer, theme, "管理 Mod", subtitle,
                                status=view.status))

    game = view.game
    if bool(getattr(game, "installed", False)):
        text = (f"当前启用：{getattr(game, 'name', '未知 Mod')}"
                f" v{getattr(game, 'version', '?')}")
        color = GREEN
    else:
        text = "当前未启用 Mod · 安装前会自动备份原始文件"
        color = (212, 190, 207)
    text = fit_text(theme, text, "ui", 11.2, 490)
    draw_dot(layer, theme, CL + 5, 168, color=color, radius=3.0)
    draw_text(draw, theme, (CL + 15, 160), text, kind="ui", size=11.2,
              fill=(224, 204, 220))

    per_page = 4
    total_pages = max(1, (len(view.mods) + per_page - 1) // per_page)
    page = max(0, min(int(view.mod_page), total_pages - 1))
    visible = view.mods[page * per_page:(page + 1) * per_page]

    if not visible:
        draw_text(draw, theme, (CX, 330), "还没有可用的 Mod",
                  kind="ui", size=19, fill=TEXT_DIM, anchor="mt")
        draw_text(draw, theme, (CX, 366),
                  "把 .zip Mod 包导入管理器，或点击下方「导入 Mod 包」",
                  kind="ui", size=10.5, fill=TEXT_FAINT, anchor="mt")
    else:
        for index, mod in enumerate(visible):
            _draw_mod_row(layer, theme, view, mod, 196 + index * 92, regions)
        if len(view.mods) <= 2:
            _draw_format_hint(layer, theme, view, regions)

    draw_button(layer, theme, (CL, 578, CL + 138, 612), "＋  导入 Mod 包",
                primary=True, hover=view.hover == "action:import", size=10.8)
    regions.append(Region("action:import", theme.box(CL, 578, CL + 138, 612)))
    draw_button(layer, theme, (CL + 150, 578, CL + 280, 612), "打开 Mod 目录",
                hover=view.hover == "action:open_mods", size=10.8)
    regions.append(Region("action:open_mods", theme.box(CL + 150, 578, CL + 280, 612)))

    if total_pages > 1:
        draw_button(layer, theme, (CR - 76, 578, CR - 38, 612), "‹",
                    hover=view.hover == "pager:mods:prev", size=11)
        draw_button(layer, theme, (CR - 34, 578, CR, 612), "›",
                    hover=view.hover == "pager:mods:next", size=11)
        draw_text(draw, theme, (CR - 57, 586), f"{page + 1}/{total_pages}",
                  kind="ui", size=9.6, fill=TEXT_DIM, anchor="mt")
        regions.append(Region("pager:mods:prev", theme.box(CR - 76, 578, CR - 38, 612)))
        regions.append(Region("pager:mods:next", theme.box(CR - 34, 578, CR, 612)))
    else:
        draw_text(draw, theme, (CR, 588), "1 / 1", kind="ui", size=9.6,
                  fill=TEXT_MUTED, anchor="rt")

    image.alpha_composite(layer)
    return regions


def _draw_mod_row(layer: Image.Image, theme: Theme, view: View, mod,
                  y: float, regions: list[Region]) -> None:
    hovered = view.hover == f"mod:row:{mod.key}"
    draw_card(layer, theme, (CL, y, CR, y + 82),
              fill=(255, 255, 255, 22 if hovered else 12), radius=14,
              border=(255, 240, 250, 20 if hovered else 10))

    installed = view.active_key == mod.key
    draw = ImageDraw.Draw(layer)
    if installed:
        draw.rounded_rectangle(theme.box(CL, y + 14, CL + 3, y + 68),
                               radius=theme.px(1.5), fill=_alpha(GREEN, 220))

    name = fit_text(theme, f"{mod.name}  ·  {mod.version}", "ui", 16, 282)
    draw_text(draw, theme, (CL + 18, y + 13), name, kind="ui", size=16,
              fill=(252, 240, 249))
    if not getattr(mod, "valid", False):
        meta = f"⚠ {mod.error}"
        meta_color = WARN
    else:
        meta = (f"{mod.source_label} · {mod.file_count} 个文件"
                f" · {_size_text(mod.total_size)}")
        meta_color = TEXT_FAINT
    meta = fit_text(theme, meta, "ui", 9.8, 280)
    draw_text(draw, theme, (CL + 18, y + 46), meta, kind="ui", size=9.8,
              fill=meta_color)

    if not getattr(mod, "valid", False):
        chip_text, chip_color = "包错误", WARN
    elif installed:
        chip_text, chip_color = "已启用", GREEN
    elif getattr(mod, "source", "") == "builtin":
        chip_text, chip_color = "内置", ACCENT
    else:
        chip_text, chip_color = "未启用", (188, 168, 186)
    draw_chip(layer, theme, (CR - 214, y + 12, CR - 148, y + 36), chip_text,
              color=chip_color, size=9.6)

    if installed:
        action_label = "停用"
        action_id = f"mod:uninstall:{mod.key}"
    else:
        action_label = "安装"
        action_id = f"mod:install:{mod.key}"
    disabled = not getattr(mod, "valid", False)
    draw_button(layer, theme, (CR - 70, y + 25, CR, y + 57), action_label,
                primary=not disabled, hover=view.hover == action_id, size=10.5,
                disabled=disabled)
    regions.append(Region(action_id, theme.box(CR - 70, y + 25, CR, y + 57)))

    verify_id = f"mod:verify:{mod.key}"
    draw_button(layer, theme, (CR - 138, y + 25, CR - 78, y + 57), "校验",
                hover=view.hover == verify_id, size=10.5, disabled=disabled)
    regions.append(Region(verify_id, theme.box(CR - 138, y + 25, CR - 78, y + 57)))

    regions.append(Region(f"mod:row:{mod.key}", theme.box(CL + 6, y + 4, CR - 224, y + 78)))


def _size_text(size: int) -> str:
    try:
        from mm_core import human_size
        return human_size(size)
    except Exception:  # noqa: BLE001
        return f"{size} B"


def _draw_format_hint(layer: Image.Image, theme: Theme, view: View,
                      regions: list[Region]) -> None:
    """Mod 较少时，用一段说明填补留白并解释 Mod 包格式。"""
    draw = ImageDraw.Draw(layer)
    top = 330
    draw_gradient_line(layer, theme, CL + 36, CR - 36, top,
                       color=(255, 225, 240), alpha=45, thickness=1.0)
    draw_text(draw, theme, (CX, top + 22), "Mod 包格式",
              kind="ui", size=11, fill=(214, 188, 210), anchor="mt")
    draw_text(draw, theme, (CX, top + 46),
              "zip 内需包含 manifest.json，files 列出 path / sha256 / size",
              kind="ui", size=9.6, fill=(196, 172, 191), anchor="mt")
    draw_text(draw, theme, (CX, top + 65),
              "文件安装到 Wavetale_Data\\ 并逐文件校验；失败自动回滚",
              kind="ui", size=9.6, fill=(196, 172, 191), anchor="mt")
    action = "mods:format"
    draw_button(layer, theme, (CX - 70, top + 88, CX + 70, top + 118),
                "格式说明", hover=view.hover == action, size=9.8)
    regions.append(Region(action, theme.box(CX - 70, top + 88, CX + 70, top + 118)))

    # Mod 开发指南入口（浏览器打开仓库文档）
    guide_action = "mods:dev_guide"
    guide_hover = view.hover == guide_action
    guide_label = "查看开发指南  ›"
    guide_w = text_width(theme, guide_label, "ui", 9.8)
    draw_text(draw, theme, (CX, top + 132), guide_label, kind="ui", size=9.8,
              fill=ACCENT_BRIGHT if guide_hover else (206, 180, 200),
              anchor="mt")
    if guide_hover:
        draw_gradient_line(layer, theme, CX - guide_w / 2, CX + guide_w / 2,
                           top + 149, color=ACCENT, alpha=175, thickness=1.0)
    regions.append(Region(guide_action,
                          theme.box(CX - guide_w / 2 - 8, top + 124,
                                    CX + guide_w / 2 + 8, top + 152)))


# --------------------------------------------------------------------------
# 备份页
# --------------------------------------------------------------------------

def _page_backups(image: Image.Image, theme: Theme, view: View) -> list[Region]:
    regions: list[Region] = []
    layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)

    total_size = sum(int(getattr(item, "total_size", 0)) for item in view.backups)
    subtitle = (f"共 {len(view.backups)} 份备份 · 占用 {_size_text(total_size)}"
                " · 恢复前会自动再备份一次")
    regions.extend(_draw_header(layer, theme, "备份与恢复", subtitle,
                                status=view.status))
    draw_text(draw, theme, (CL, 160),
              "原始文件保存在 Wavetale_Data\\.chs_backup\\；可随时恢复任一快照。",
              kind="ui", size=9.8, fill=(212, 190, 207))

    per_page = 4
    total_pages = max(1, (len(view.backups) + per_page - 1) // per_page)
    page = max(0, min(int(view.backup_page), total_pages - 1))
    visible = view.backups[page * per_page:(page + 1) * per_page]

    if not visible:
        draw_text(draw, theme, (CX, 330), "还没有备份",
                  kind="ui", size=19, fill=TEXT_DIM, anchor="mt")
        draw_text(draw, theme, (CX, 366),
                  "启用 Mod 时，管理器会自动将原始文件备份到这里",
                  kind="ui", size=10.5, fill=TEXT_FAINT, anchor="mt")
    else:
        for index, backup in enumerate(visible):
            _draw_backup_row(layer, theme, view, backup, 190 + index * 92, regions)

    draw_button(layer, theme, (CL, 578, CL + 136, 612), "打开备份目录",
                hover=view.hover == "action:open_backups", size=10.8)
    regions.append(Region("action:open_backups", theme.box(CL, 578, CL + 136, 612)))

    if total_pages > 1:
        draw_button(layer, theme, (CR - 76, 578, CR - 38, 612), "‹",
                    hover=view.hover == "pager:backups:prev", size=11)
        draw_button(layer, theme, (CR - 34, 578, CR, 612), "›",
                    hover=view.hover == "pager:backups:next", size=11)
        draw_text(draw, theme, (CR - 57, 586), f"{page + 1}/{total_pages}",
                  kind="ui", size=9.6, fill=TEXT_DIM, anchor="mt")
        regions.append(Region("pager:backups:prev", theme.box(CR - 76, 578, CR - 38, 612)))
        regions.append(Region("pager:backups:next", theme.box(CR - 34, 578, CR, 612)))
    else:
        draw_text(draw, theme, (CR, 588), "1 / 1", kind="ui", size=9.6,
                  fill=TEXT_MUTED, anchor="rt")

    image.alpha_composite(layer)
    return regions


def _draw_backup_row(layer: Image.Image, theme: Theme, view: View, backup,
                     y: float, regions: list[Region]) -> None:
    hovered = view.hover == f"backup:row:{backup.name}"
    draw_card(layer, theme, (CL, y, CR, y + 82),
              fill=(255, 255, 255, 22 if hovered else 12), radius=14,
              border=(255, 240, 250, 20 if hovered else 10))
    draw = ImageDraw.Draw(layer)

    draw_text(draw, theme, (CL + 18, y + 13), backup.time_label,
              kind="ui", size=16, fill=(252, 240, 249))
    kind_label = {"safety": "恢复前安全备份", "install": "安装前备份",
                  "orphan": "缺少清单"}.get(getattr(backup, "kind", ""), "备份")
    if getattr(backup, "error", ""):
        meta = f"⚠ {backup.error}"
        meta_color = WARN
    else:
        meta = f"{backup.file_count} 个文件 · {_size_text(backup.total_size)} · {kind_label}"
        meta_color = TEXT_FAINT
    meta = fit_text(theme, meta, "ui", 9.8, 250)
    draw_text(draw, theme, (CL + 18, y + 46), meta, kind="ui", size=9.8,
              fill=meta_color)

    if getattr(backup, "is_active", False):
        draw_chip(layer, theme, (CR - 238, y + 12, CR - 148, y + 36), "当前使用中",
                  color=GREEN, size=9)
    elif getattr(backup, "kind", "") == "safety":
        draw_chip(layer, theme, (CR - 226, y + 12, CR - 148, y + 36), "安全备份",
                  color=ACCENT, size=9)

    can_restore = not getattr(backup, "error", "")
    draw_button(layer, theme, (CR - 70, y + 25, CR, y + 57), "恢复",
                primary=True, hover=view.hover == f"backup:restore:{backup.name}",
                size=10.5, disabled=not can_restore)
    regions.append(Region(f"backup:restore:{backup.name}",
                          theme.box(CR - 70, y + 25, CR, y + 57)))
    draw_button(layer, theme, (CR - 138, y + 25, CR - 78, y + 57), "删除",
                danger=True, hover=view.hover == f"backup:delete:{backup.name}",
                size=10.5, disabled=getattr(backup, "is_active", False))
    regions.append(Region(f"backup:delete:{backup.name}",
                          theme.box(CR - 138, y + 25, CR - 78, y + 57)))

    regions.append(Region(f"backup:row:{backup.name}",
                          theme.box(CL + 6, y + 4, CR - 246, y + 78)))


# --------------------------------------------------------------------------
# 设置页
# --------------------------------------------------------------------------

def _page_settings(image: Image.Image, theme: Theme, view: View) -> list[Region]:
    regions: list[Region] = []
    layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    regions.extend(_draw_header(
        layer, theme, "设置与关于", "游戏路径、Mod 目录、启动参数与诊断日志",
        status=view.status))

    game_path = str(getattr(view.game, "path", "") or "尚未选择")
    rows = [
        (176, "游戏目录", game_path, [("浏览…", "settings:browse"),
                                     ("重新检测", "settings:detect")]),
        (246, "Mod 包目录", view.mods_dir or "—", [("打开", "settings:open_mods")]),
        (316, "启动参数", view.launch_args or "（未设置）",
         [("编辑", "settings:edit_args")]),
    ]
    for y, label, value, buttons in rows:
        draw_text(draw, theme, (CL, y), label, kind="ui", size=9.8,
                  fill=(206, 180, 199))
        shown = fit_text(theme, value, "ui", 11.8, 300)
        draw_text(draw, theme, (CL, y + 19), shown, kind="ui", size=11.8,
                  fill=(238, 222, 236))
        draw.line([(CL, y + 47), (CR, y + 47)],
                  fill=(255, 240, 250, 16), width=max(1, theme.px(1)))
        x_right = CR
        for button_label, action in reversed(buttons):
            width = 74 if len(button_label) <= 3 else 88
            box = (x_right - width, y + 5, x_right, y + 37)
            draw_button(layer, theme, box, button_label,
                        hover=view.hover == action, size=10.3)
            regions.append(Region(action, theme.box(*box)))
            x_right -= width + 8

    toggle_y = 400
    draw_text(draw, theme, (CL, toggle_y), "停用 Mod 时保留备份",
              kind="ui", size=11.8, fill=(238, 222, 236))
    draw_text(draw, theme, (CL, toggle_y + 22),
              "推荐开启：停用后仍可从「备份与恢复」页还原",
              kind="ui", size=9.4, fill=(198, 174, 194))
    track = (CR - 56, toggle_y - 2, CR, toggle_y + 24)
    draw.rounded_rectangle(theme.box(*track), radius=theme.px(13),
                           fill=_alpha(GREEN, 75) if view.keep_backup
                           else (255, 255, 255, 26))
    knob_x = CR - 15 if view.keep_backup else CR - 41
    draw.ellipse(theme.box(knob_x - 10, toggle_y + 1, knob_x + 10, toggle_y + 21),
                 fill=_alpha(GREEN, 235) if view.keep_backup
                 else (210, 190, 206, 220))
    regions.append(Region("settings:toggle_keep",
                          theme.box(CR - 72, toggle_y - 8, CR + 8, toggle_y + 32)))
    draw.line([(CL, 462), (CR, 462)], fill=(255, 240, 250, 16),
              width=max(1, theme.px(1)))

    version_text = f"管理器 v{view.app_version}"
    if view.payload_version:
        version_text += f" · 内置数据包 v{view.payload_version}"
    draw_text(draw, theme, (CL, 472), version_text, kind="ui", size=10.8,
              fill=TEXT_DIM)
    log_shown = fit_text(theme, view.log_path or "—", "ui", 9.4, 430)
    draw_text(draw, theme, (CL, 496), f"日志：{log_shown}", kind="ui", size=9.4,
              fill=(194, 168, 188))
    draw_button(layer, theme, (CR - 78, 466, CR, 498), "打开日志",
                hover=view.hover == "settings:open_log", size=10.2)
    regions.append(Region("settings:open_log", theme.box(CR - 78, 466, CR, 498)))

    # Mod 开发指南入口（浏览器打开仓库文档）
    guide_hover = view.hover == "link:dev_guide"
    guide_label = "Mod 开发指南"
    guide_w = text_width(theme, guide_label, "ui", 10.6)
    draw_text(draw, theme, (CL, 520), guide_label, kind="ui", size=10.6,
              fill=ACCENT_BRIGHT if guide_hover else TEXT_DIM)
    draw_text(draw, theme, (CL + guide_w + 7, 521), "›", kind="ui", size=10.6,
              fill=ACCENT if guide_hover else TEXT_FAINT)
    draw_text(draw, theme, (CL + guide_w + 26, 523),
              "在浏览器中查看打包与开发说明", kind="ui", size=9,
              fill=(180, 156, 178))
    if guide_hover:
        draw_gradient_line(layer, theme, CL, CL + guide_w + 4, 538,
                           color=ACCENT, alpha=175, thickness=1.0)
    regions.append(Region("link:dev_guide",
                          theme.box(CL - 6, 512, CL + guide_w + 22, 540)))

    if getattr(view, "payload_error", ""):
        draw_text(draw, theme, (CL, 546),
                  fit_text(theme, "⚠ " + view.payload_error, "ui", 9.4, 500),
                  kind="ui", size=9.4, fill=WARN)

    draw_button(layer, theme, (CL, 574, CL + 128, 608), "保存并返回",
                primary=True, hover=view.hover == "settings:save", size=10.8)
    regions.append(Region("settings:save", theme.box(CL, 574, CL + 128, 608)))
    draw_button(layer, theme, (CL + 140, 574, CL + 212, 608), "返回",
                hover=view.hover == "settings:back", size=10.8)
    regions.append(Region("settings:back", theme.box(CL + 140, 574, CL + 212, 608)))

    image.alpha_composite(layer)
    return regions


# --------------------------------------------------------------------------
# 弹窗 / 忙碌遮罩
# --------------------------------------------------------------------------

def _wrap_text(theme: Theme, text: str, kind: str, size: float, max_width: int):
    font = theme.font(kind, size)
    lines: list[str] = []
    for paragraph in str(text).splitlines() or [""]:
        if not paragraph:
            lines.append("")
            continue
        current = ""
        for char in paragraph:
            candidate = current + char
            if font.getlength(candidate) <= max_width or not current:
                current = candidate
            else:
                lines.append(current)
                current = char
        if current:
            lines.append(current)
    return lines


def input_rect(theme: Theme, modal: dict) -> tuple[int, int, int, int]:
    return theme.box(CX - 200, 326, CX + 200, 364)


def _draw_modal(image: Image.Image, theme: Theme, view: View,
                modal: dict | None = None) -> list[Region]:
    modal = modal if modal is not None else (view.modal or {})
    regions: list[Region] = []
    layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
    layer.alpha_composite(Image.new("RGBA", image.size, (14, 5, 18, 172)))
    draw = ImageDraw.Draw(layer)

    kind = str(modal.get("kind") or "info")
    title = str(modal.get("title") or "")
    lines = list(modal.get("lines") or [])
    buttons = list(modal.get("buttons") or [])
    busy = kind == "busy"

    if busy:
        card_w, card_h = 520, 226
    elif kind == "input":
        card_w, card_h = 560, 262
    else:
        lines = _wrap_text(theme, "\n".join(lines), "ui", 11.2, theme.px(456))
        card_w = 560
        card_h = max(230, 120 + max(1, len(lines)) * theme.px(22) + 62)

    cx, cy = CX, 340
    x0, y0 = cx - card_w / 2, cy - card_h / 2
    x1, y1 = cx + card_w / 2, cy + card_h / 2

    shadow = Image.new("RGBA", image.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle(
        theme.box(x0 + 4, y0 + 12, x1 + 4, y1 + 12), radius=theme.px(20),
        fill=(6, 1, 8, 200))
    shadow = shadow.filter(ImageFilter.GaussianBlur(theme.px(18)))
    layer.alpha_composite(shadow)

    draw.rounded_rectangle(theme.box(x0, y0, x1, y1), radius=theme.px(18),
                           fill=(46, 33, 49, 252),
                           outline=(255, 220, 240, 62), width=max(1, theme.px(1)))
    draw.line([(theme.px(x0 + 28), theme.px(y0 + 1)),
               (theme.px(x1 - 28), theme.px(y0 + 1))],
              fill=(255, 240, 250, 52), width=max(1, theme.px(1)))

    draw_text(draw, theme, (cx, y0 + 24), title, kind="ui", size=18.5,
              fill=TEXT, anchor="mt", shadow=True)
    draw_gradient_line(layer, theme, cx - 52, cx + 52, y0 + 55,
                       color=ACCENT, alpha=150)

    if busy:
        fraction = max(0.0, min(1.0, float(modal.get("progress") or 0.0)))
        label = str(modal.get("label") or "正在处理 …")
        draw_text(draw, theme, (x0 + 32, y0 + 82),
                  fit_text(theme, label, "ui", 10.8, 330), kind="ui", size=10.8,
                  fill=TEXT_DIM)
        draw_text(draw, theme, (x1 - 32, y0 + 82), f"{int(fraction * 100)}%",
                  kind="latin", size=11, fill=ACCENT, anchor="rt")
        track = theme.box(x0 + 32, y0 + 106, x1 - 32, y0 + 114)
        draw.rounded_rectangle(track, radius=theme.px(4),
                               fill=(255, 255, 255, 26))
        if fraction > 0:
            fill_box = (track[0], track[1],
                        track[0] + int((track[2] - track[0]) * fraction), track[3])
            draw.rounded_rectangle(fill_box, radius=theme.px(4),
                                   fill=_alpha(ACCENT, 230))
        log_y = y0 + 134
        for line in list(modal.get("logs") or [])[-3:]:
            draw_text(draw, theme, (x0 + 32, log_y),
                      fit_text(theme, line, "ui", 9.2, 450), kind="ui", size=9.2,
                      fill=(174, 148, 170))
            log_y += theme.px(17)
        draw_text(draw, theme, (cx, y1 - 24), "请保持窗口开启，操作完成后会自动关闭",
                  kind="ui", size=8.8, fill=(178, 154, 176), anchor="mt")
    elif kind == "input":
        draw_text(draw, theme, (cx, y0 + 78),
                  fit_text(theme, str(modal.get("label") or ""), "ui", 10.2, 460),
                  kind="ui", size=10.2, fill=TEXT_FAINT, anchor="mt")
        draw.rounded_rectangle(input_rect(theme, modal), radius=theme.px(10),
                               fill=(24, 15, 28, 238),
                               outline=(255, 220, 240, 60),
                               width=max(1, theme.px(1)))
        regions.append(Region("modal_input", input_rect(theme, modal), cursor="xterm"))
        hint = str(modal.get("hint") or "")
        if hint:
            draw_text(draw, theme, (cx, y0 + 170),
                      fit_text(theme, hint, "ui", 9.2, 430), kind="ui", size=9.2,
                      fill=(182, 158, 181), anchor="mt")
    else:
        line_y = y0 + 80
        for line in lines:
            draw_text(draw, theme, (cx, line_y), line, kind="ui", size=11.2,
                      fill=TEXT_DIM, anchor="mt")
            line_y += theme.px(22)

    if not busy:
        count = max(1, len(buttons))
        total_w = count * 132 + (count - 1) * 12
        bx = cx - total_w / 2
        by = y1 - 50
        for index, button in enumerate(buttons):
            label = str(button.get("label") or "确定")
            action = str(button.get("id") or f"modal:{index}")
            box = (bx + index * 144, by, bx + index * 144 + 132, by + 34)
            draw_button(layer, theme, box, label,
                        primary=bool(button.get("primary")),
                        danger=bool(button.get("danger")),
                        hover=view.hover == action, size=10.8)
            regions.append(Region(action, theme.box(*box)))
        if buttons:
            default = next((b for b in buttons if b.get("default")), buttons[-1])
            modal["default_id"] = default.get("id")

    image.alpha_composite(layer)
    return regions


# --------------------------------------------------------------------------
# 入口
# --------------------------------------------------------------------------

@lru_cache(maxsize=4)
def _base_image(width: int, height: int) -> Image.Image:
    """背景 + 静态面板（缓存，避免每帧重绘）。"""
    image = background(width, height).copy().convert("RGBA")
    panel_layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
    theme = Theme(scale=width / 1000.0)
    _draw_panel(panel_layer, theme, image)
    return Image.alpha_composite(image, panel_layer)


def render(view: View) -> tuple[Image.Image, list[Region]]:
    theme = Theme(view.scale)
    image = _base_image(theme.W, theme.H).copy()

    page = str(view.page or "main")
    if page == "mods":
        regions = _page_mods(image, theme, view)
    elif page == "backups":
        regions = _page_backups(image, theme, view)
    elif page == "settings":
        regions = _page_settings(image, theme, view)
    else:
        regions = _page_main(image, theme, view)

    if view.modal:
        regions.extend(_draw_modal(image, theme, view))
    elif view.busy:
        busy_modal = {
            "kind": "busy",
            "title": "正在处理 …",
            "progress": view.progress,
            "label": view.progress_label,
            "logs": list(view.busy_log),
        }
        regions.extend(_draw_modal(image, theme, view, busy_modal))

    return image.convert("RGB"), regions


def save_png(view: View, path) -> tuple[int, int]:
    image, _regions = render(view)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    image.save(target, "PNG", optimize=True)
    return image.size
