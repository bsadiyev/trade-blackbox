"""The program icon: an orange flight recorder box, white slanted stripes, a dark slot (D212).

One list of shapes on a 64 x 64 grid draws both outputs, so they cannot drift apart:
- `icon.svg`, the source and the favicon of the local pages (embedded as a data URI);
- `blackbox.ico`, the Windows icon of `TradeBlackbox.exe`, PNG images at 16-256 px.

Colours are the design system's tokens. Standard library only (the rasteriser supersamples
each pixel). Run from `python/`:  python packaging/icon.py
"""

from __future__ import annotations

import struct
import sys
import zlib
from itertools import groupby
from pathlib import Path
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
SVG_FILE = HERE / "icon.svg"
ICO_FILE = HERE / "blackbox.ico"
ICO_SIZES = (16, 24, 32, 48, 64, 256)

ORANGE = "#ff5f15"  # orange: the box, brand only
WHITE = "#f2f4f6"  # the stripes
CASING_INK = "#111111"  # casing-ink: the slot

BOX = (3.0, 3.0, 61.0, 61.0)
BOX_RADIUS = 7.0
BOX_SHAPE = ("rrect", *BOX, BOX_RADIUS, ORANGE)
# The stripes: top and bottom, the left end of the first one's foot, the step between two, the width
# of one and how far it leans to the right.
STRIPE_TOP, STRIPE_BOTTOM = 40.0, 53.0
STRIPE_START, STRIPE_STEP, STRIPE_WIDTH, STRIPE_LEAN = -7.0, 18.0, 9.0, 11.0


def _stripes() -> list[list[tuple[float, float]]]:
    """White parallelograms across the box; the first and the last one are cut by its sides."""
    out = []
    x = STRIPE_START
    while x < BOX[2]:
        top = x + STRIPE_LEAN
        out.append(
            [
                (x, STRIPE_BOTTOM),
                (top, STRIPE_TOP),
                (top + STRIPE_WIDTH, STRIPE_TOP),
                (x + STRIPE_WIDTH, STRIPE_BOTTOM),
            ]
        )
        x += STRIPE_STEP
    return out


def shapes() -> list[tuple]:
    """Painter's order. ("rrect", x0, y0, x1, y1, r, colour) or ("poly", points, colour), which
    is cut by the box."""
    return [
        BOX_SHAPE,
        *(("poly", p, WHITE) for p in _stripes()),
        ("rrect", 19.0, 19.0, 45.0, 24.0, 2.5, CASING_INK),
    ]


# --------------------------------------------------------------------------- SVG


def _n(v: float) -> str:
    return f"{v:g}"


def _rect(x0: float, y0: float, x1: float, y1: float, r: float, attrs: str = "") -> str:
    return (
        f'<rect x="{_n(x0)}" y="{_n(y0)}" width="{_n(x1 - x0)}" height="{_n(y1 - y0)}" '
        f'rx="{_n(r)}"{attrs}/>'
    )


def render_svg() -> str:
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">',
        f'<clipPath id="b">{_rect(*BOX, BOX_RADIUS)}</clipPath>',
    ]
    for kind, group in groupby(shapes(), key=lambda s: s[0]):
        if kind == "rrect":
            parts += [_rect(*s[1:6], f' fill="{s[6]}"') for s in group]
        else:
            stripes = list(group)
            polys = "".join(
                '<polygon points="' + " ".join(f"{_n(x)},{_n(y)}" for x, y in s[1]) + '"/>'
                for s in stripes
            )
            parts.append(f'<g clip-path="url(#b)" fill="{stripes[0][2]}">{polys}</g>')
    parts.append("</svg>")
    return "".join(parts) + "\n"


def favicon_link() -> str:
    """The `<link>` line the local pages carry (their CSP allows `img-src data:`)."""
    # Spaces, quotes, "#" and "<>" are escaped for the attribute and the URL; ":" so the page
    # holds no "http://" (the SVG namespace is not a request).
    data = quote(render_svg().strip(), safe="=/,.-")
    return f'<link rel="icon" href="data:image/svg+xml,{data}">'


# --------------------------------------------------------------------------- raster


def _rgb(col: str) -> tuple[int, int, int]:
    return int(col[1:3], 16), int(col[3:5], 16), int(col[5:7], 16)


def _inside(s: tuple, x: float, y: float) -> bool:
    if s[0] == "rrect":
        _, a, b, c, d, r, _col = s
        if not (a <= x <= c and b <= y <= d):
            return False
        cx = min(max(x, a + r), c - r)
        cy = min(max(y, b + r), d - r)
        return (x - cx) ** 2 + (y - cy) ** 2 <= r * r
    _, pts, _col = s
    if not (STRIPE_TOP <= y <= STRIPE_BOTTOM and _inside(BOX_SHAPE, x, y)):
        return False
    sign = 0
    for i, (px, py) in enumerate(pts):
        qx, qy = pts[(i + 1) % len(pts)]
        cross = (qx - px) * (y - py) - (qy - py) * (x - px)
        if cross != 0:
            if sign and (cross > 0) != (sign > 0):
                return False
            sign = 1 if cross > 0 else -1
    return True


def render_rgba(size: int, samples: int = 4) -> bytes:
    """RGBA pixels, each averaged over samples x samples points (alpha at the edge of the box)."""
    order = shapes()[::-1]
    cols = [(*_rgb(s[-1]), 255) for s in order]
    spans = [(s[2], s[4]) if s[0] == "rrect" else (STRIPE_TOP, STRIPE_BOTTOM) for s in order]
    scale = 64.0 / size
    out = bytearray()
    for py in range(size):
        # only the shapes that this row of pixels reaches
        row = [
            (s, c)
            for s, c, (top, bottom) in zip(order, cols, spans, strict=True)
            if top <= (py + 1) * scale and bottom >= py * scale
        ]
        for px in range(size):
            acc = [0, 0, 0, 0]
            for sy in range(samples):
                y = (py + (sy + 0.5) / samples) * scale
                for sx in range(samples):
                    x = (px + (sx + 0.5) / samples) * scale
                    for s, c in row:
                        if _inside(s, x, y):
                            for i in range(4):
                                acc[i] += c[i]
                            break
            n = samples * samples
            alpha = acc[3] / n
            if alpha:
                out += bytes((round(acc[0] / n * 255 / alpha), round(acc[1] / n * 255 / alpha)))
                out += bytes((round(acc[2] / n * 255 / alpha), round(alpha)))
            else:
                out += b"\0\0\0\0"
    return bytes(out)


def png(size: int, rgba: bytes) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    rows = b"".join(b"\0" + rgba[y * size * 4 : (y + 1) * size * 4] for y in range(size))
    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows, 9))
        + chunk(b"IEND", b"")
    )


def render_ico(sizes: tuple[int, ...] = ICO_SIZES) -> bytes:
    images = [png(s, render_rgba(s, 8 if s <= 32 else 4)) for s in sizes]
    head = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = b""
    for s, img in zip(sizes, images, strict=True):
        dim = 0 if s >= 256 else s
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(img), offset)
        offset += len(img)
    return head + entries + b"".join(images)


def main() -> int:
    SVG_FILE.write_text(render_svg(), encoding="utf-8", newline="\n")
    ICO_FILE.write_bytes(render_ico())
    print(f"wrote {SVG_FILE.name} and {ICO_FILE.name} ({', '.join(map(str, ICO_SIZES))} px)")
    print(favicon_link())
    return 0


if __name__ == "__main__":
    sys.exit(main())
