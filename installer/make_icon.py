"""生成安装器图标 installer/icon.ico（纯标准库，无需 Pillow）。

画面：深蓝圆角方块 + 三道青色波浪，呼应 Wavetale 的水面主题。
先渲染 1024x1024 主图，再逐级降采样到 256/128/64/48/32/16，
最后写成 32 位 BMP 图标的 .ico（Windows 全版本兼容）。
"""

from __future__ import annotations

import argparse
import math
import os
import struct
from pathlib import Path

MASTER = 1024
BG_TOP = (18, 58, 92)
BG_BOTTOM = (8, 22, 39)
WAVES = (
    # (基线 y, 振幅, 频率, 相位, 半厚度, 颜色)
    (0.355, 0.042, 1.45, 0.00, 0.030, (102, 224, 255)),
    (0.520, 0.052, 1.10, 0.38, 0.036, (56, 189, 248)),
    (0.700, 0.038, 1.75, 0.72, 0.028, (140, 233, 214)),
)
RADIUS = 0.235


def _rounded_alpha(x: float, y: float) -> float:
    r = RADIUS
    if x < 0.0 or x > 1.0 or y < 0.0 or y > 1.0:
        return 0.0
    if r <= x <= 1.0 - r or r <= y <= 1.0 - r:
        return 1.0
    cx = r if x < r else 1.0 - r
    cy = r if y < r else 1.0 - r
    dist = math.hypot(x - cx, y - cy)
    return 1.0 if dist <= r else 0.0


def _blend(dst, src, t: float):
    return (
        int(dst[0] + (src[0] - dst[0]) * t),
        int(dst[1] + (src[1] - dst[1]) * t),
        int(dst[2] + (src[2] - dst[2]) * t),
    )


def render_master() -> list[list[tuple[int, int, int, int]]]:
    sin_tables = []
    for _y0, amp, freq, phase, _half, _color in WAVES:
        sin_tables.append(
            [
                amp * math.sin(2.0 * math.pi * (freq * (i + 0.5) / MASTER + phase))
                for i in range(MASTER)
            ]
        )

    rows: list[list[tuple[int, int, int, int]]] = []
    for py in range(MASTER):
        y = (py + 0.5) / MASTER
        row: list[tuple[int, int, int, int]] = []
        for px in range(MASTER):
            x = (px + 0.5) / MASTER
            alpha = _rounded_alpha(x, y)
            if alpha <= 0.0:
                row.append((0, 0, 0, 0))
                continue
            t = y
            base = (
                int(BG_TOP[0] + (BG_BOTTOM[0] - BG_TOP[0]) * t),
                int(BG_TOP[1] + (BG_BOTTOM[1] - BG_TOP[1]) * t),
                int(BG_TOP[2] + (BG_BOTTOM[2] - BG_TOP[2]) * t),
            )
            # 微弱高光，避免纯色死板
            glow = max(0.0, 1.0 - math.hypot(x - 0.32, y - 0.24) * 2.2) * 0.16
            color = _blend(base, (120, 190, 235), glow)

            coverage = 0.0
            hit_color = None
            for idx, (y0, _amp, _freq, _phase, half, wave_color) in enumerate(WAVES):
                dist = abs(y - (y0 + sin_tables[idx][px]))
                if dist < half:
                    c = min(1.0, (half - dist) / (half * 0.55) + 0.35)
                    if c > coverage:
                        coverage = c
                        hit_color = wave_color
            if hit_color is not None and coverage > 0.0:
                color = _blend(color, hit_color, min(1.0, coverage))
            row.append((color[0], color[1], color[2], 255))
        rows.append(row)
    return rows


def downsample(rows, target: int):
    src = len(rows)
    if src == target:
        return rows
    factor = src // target
    out = []
    for ty in range(target):
        line = []
        for tx in range(target):
            r = g = b = a = 0
            for dy in range(factor):
                row = rows[ty * factor + dy]
                for dx in range(factor):
                    pr, pg, pb, pa = row[tx * factor + dx]
                    r += pr
                    g += pg
                    b += pb
                    a += pa
            n = factor * factor
            line.append((r // n, g // n, b // n, a // n))
        out.append(line)
    return out


def _ico_image(rows) -> bytes:
    size = len(rows)
    header = struct.pack(
        "<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, size * size * 4, 0, 0, 0, 0
    )
    xor = bytearray()
    for y in range(size - 1, -1, -1):
        for r, g, b, a in rows[y]:
            xor += bytes((b, g, r, a))
    mask_row = ((size + 31) // 32) * 4
    and_mask = bytes(mask_row * size)
    return header + bytes(xor) + and_mask


def build_ico(out_path: Path, sizes=(16, 32, 48, 64, 128, 256)) -> None:
    master = render_master()
    images = []
    for size in sorted(sizes, reverse=True):
        rows = downsample(master, size)
        images.append((size, _ico_image(rows)))

    count = len(images)
    offset = 6 + 16 * count
    entries = bytearray()
    payload = bytearray()
    for size, blob in images:
        width = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", width, width, 0, 0, 1, 32, len(blob), offset)
        payload += blob
        offset += len(blob)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(out_path.name + ".building")
    with open(tmp, "wb") as f:
        f.write(struct.pack("<HHH", 0, 1, count))
        f.write(entries)
        f.write(payload)
    os.replace(tmp, out_path)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="生成 Wavetale CHS 安装器图标")
    parser.add_argument("--out", default=str(Path(__file__).with_name("icon.ico")))
    args = parser.parse_args(argv)
    out = Path(args.out)
    build_ico(out)
    print(f"[图标] 已生成 {out}  ({out.stat().st_size} 字节)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
