#!/usr/bin/env python3
"""Generate Hassfest-compliant brand PNG assets for DomoLink Eau (pure Python, zero deps)."""
from __future__ import annotations

import math
from pathlib import Path
import struct
import zlib

BRAND_DIR = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "domolink_eau"
    / "brand"
)

DROP_COLORS = [
    (14, 165, 233),  # SEDIF Cyan/Blue
    (239, 68, 68),   # Veolia Red
    (16, 185, 129),  # Suez Emerald
    (59, 130, 246),  # Saur Blue
]


def _write_png(path: Path, width: int, height: int, rgba_rows: list[bytes]) -> None:
    raw = b"".join(b"\x00" + row for row in rgba_rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw, level=9))
        + chunk(b"IEND", b"")
    )
    path.write_bytes(png)


def _in_water_drop(x: float, y: float, size: int) -> bool:
    """Teardrop water droplet centered around (0.5, 0.54) in normalized coords."""
    nx = (x / size - 0.5) / 0.25
    ny = (y / size - 0.62) / 0.25
    if ny >= 0:
        return (nx * nx + ny * ny) <= 1.0
    # Upper tapered cone from y = 0.20*size to 0.62*size
    tip_y = -1.65
    if ny < tip_y:
        return False
    t = (ny - tip_y) / (0.0 - tip_y)
    half_w = t ** 1.15
    return abs(nx) <= half_w


def _render_icon(size: int) -> list[bytes]:
    rows: list[bytes] = []
    pad = size * 0.06
    rad = size * 0.22

    for y in range(size):
        row = bytearray(size * 4)
        for x in range(size):
            idx = x * 4
            in_x = max(pad + rad - x, 0.0, x - (size - 1 - pad - rad))
            in_y = max(pad + rad - y, 0.0, y - (size - 1 - pad - rad))
            if x < pad or x > size - 1 - pad or y < pad or y > size - 1 - pad:
                continue
            if math.hypot(in_x, in_y) > rad:
                continue

            t = y / max(1, size - 1)
            r = int(13 + 10 * (1.0 - t))
            g = int(17 + 20 * (1.0 - t))
            b = int(23 + 32 * (1.0 - t))

            edge_d = min(x - pad, (size - 1 - pad) - x, y - pad, (size - 1 - pad) - y)
            if edge_d < max(2.0, size * 0.015):
                r, g, b = 14, 165, 233

            if _in_water_drop(x, y, size):
                dt = max(0.0, min(1.0, (y / size - 0.22) / 0.65))
                r = int(56 - 42 * dt)
                g = int(189 - 24 * dt)
                b = int(248 - 15 * dt)

            row[idx : idx + 4] = bytes((r, g, b, 255))
        rows.append(bytes(row))
    return rows


def _render_logo(width: int, height: int) -> list[bytes]:
    icon_rows = _render_icon(height)
    rows: list[bytes] = []
    bar_x0 = int(height * 1.08)
    bar_x1 = int(width * 0.94)
    bar_h = max(4, int(height * 0.085))
    gap = int(height * 0.055)
    start_y = (height - (4 * bar_h + 3 * gap)) // 2

    for y in range(height):
        row = bytearray(width * 4)
        row[0 : height * 4] = icon_rows[y]
        for b_idx, col in enumerate(DROP_COLORS):
            y0 = start_y + b_idx * (bar_h + gap)
            y1 = y0 + bar_h
            if y0 <= y < y1:
                span_end = bar_x1 - int((3 - b_idx) * width * 0.05)
                for x in range(bar_x0, span_end):
                    p = x * 4
                    row[p : p + 4] = bytes((*col, 245))
        rows.append(bytes(row))
    return rows


def main() -> None:
    """Generate all 4 Hassfest brand PNG files."""
    BRAND_DIR.mkdir(parents=True, exist_ok=True)
    _write_png(BRAND_DIR / "icon.png", 256, 256, _render_icon(256))
    _write_png(BRAND_DIR / "icon@2x.png", 512, 512, _render_icon(512))
    _write_png(BRAND_DIR / "logo.png", 750, 240, _render_logo(750, 240))
    _write_png(BRAND_DIR / "logo@2x.png", 1500, 480, _render_logo(1500, 480))
    print("Generated Hassfest brand assets in", BRAND_DIR)


if __name__ == "__main__":
    main()
