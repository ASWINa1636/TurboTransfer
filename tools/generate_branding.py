"""Generate TurboTransfer branding rasters from the flat vector design.

Build-time helper only; the running application loads the pre-rendered PNG/ICO
assets and never imports Pillow. The SVG master is maintained by hand and this
script mirrors its geometry so the raster assets stay in sync.

Usage: python tools/generate_branding.py
"""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "assets" / "branding"
SIZE = 512
SUPERSAMPLE = 4
SCALE = SIZE * SUPERSAMPLE
MARGIN = 16
RADIUS = 104
BLUE = (11, 63, 168)
CYAN = (23, 195, 232)
WHITE = (255, 255, 255)
NAVY = (18, 42, 74)


def gradient(size: int) -> Image.Image:
    """Diagonal deep-blue to cyan gradient, computed small then enlarged."""
    small = Image.new("RGBA", (SIZE, SIZE))
    pixels = []
    denominator = (SIZE - 1) * 2
    for y in range(SIZE):
        for x in range(SIZE):
            t = (x + y) / denominator
            pixels.append((
                round(BLUE[0] + (CYAN[0] - BLUE[0]) * t),
                round(BLUE[1] + (CYAN[1] - BLUE[1]) * t),
                round(BLUE[2] + (CYAN[2] - BLUE[2]) * t),
                255,
            ))
    small.putdata(pixels)
    return small.resize((size, size), Image.Resampling.BICUBIC)


def scaled(points):
    return [(round(x * SUPERSAMPLE), round(y * SUPERSAMPLE)) for x, y in points]


def width(value):
    return round(value * SUPERSAMPLE)


def mark(size: int) -> Image.Image:
    canvas = Image.new("RGBA", (SCALE, SCALE), (0, 0, 0, 0))
    mask = Image.new("L", (SCALE, SCALE), 0)
    mask_draw = ImageDraw.Draw(mask)
    mask_draw.rounded_rectangle(
        (width(MARGIN), width(MARGIN), SCALE - width(MARGIN), SCALE - width(MARGIN)),
        radius=width(RADIUS),
        fill=255,
    )
    canvas.paste(gradient(SCALE), (0, 0), mask)

    draw = ImageDraw.Draw(canvas)
    line_color = (255, 255, 255, 150)
    draw.line(scaled([(86, 188), (166, 188)]), fill=line_color,
              width=width(30), joint="curve")
    draw.line(scaled([(66, 256), (154, 256)]), fill=line_color,
              width=width(30), joint="curve")
    for start, end in ([(86, 188), (166, 188)], [(66, 256), (154, 256)]):
        # Pillow has no round caps; add them explicitly.
        x, y = scaled([start])[0]
        draw.ellipse((x - width(15), y - width(15), x + width(15), y + width(15)),
                     fill=line_color)
        x, y = scaled([end])[0]
        draw.ellipse((x - width(15), y - width(15), x + width(15), y + width(15)),
                     fill=line_color)

    bolt = scaled([(292, 75), (113, 287), (225, 287), (176, 437), (393, 191), (270, 191)])
    draw.polygon(bolt, fill=WHITE)
    return canvas.resize((size, size), Image.Resampling.LANCZOS)


def lockup(size: int, word_color) -> Image.Image:
    """Optional horizontal lockup for documentation; header uses mark + text."""
    scale = 2
    height = 300 * scale
    font_size = 126 * scale
    font = ImageFont.truetype("segoeuib.ttf", font_size)
    probe = Image.new("RGBA", (10, 10))
    text_width = ImageDraw.Draw(probe).textlength("TurboTransfer", font=font)
    width_px = 356 * scale + round(text_width) + 40 * scale
    canvas = Image.new("RGBA", (width_px, height), (0, 0, 0, 0))
    badge = mark(300 * scale)
    canvas.alpha_composite(badge, (0, 0))
    draw = ImageDraw.Draw(canvas)
    draw.text((356 * scale, 145 * scale), "TurboTransfer", font=font, fill=word_color,
              anchor="la")
    return canvas.resize((width_px // scale, height // scale), Image.Resampling.LANCZOS)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    logo = mark(1024)
    logo.save(OUT / "logo.png")
    icon = mark(SIZE)
    icon.save(OUT / "icon.png")
    icon.save(OUT / "icon.ico", format="ICO",
              sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    for pixels in (32, 48, 64, 128):
        logo.resize((pixels, pixels), Image.Resampling.LANCZOS).save(
            OUT / f"logo-{pixels}.png")
    lockup(1200, WHITE).save(OUT / "logo-lockup-dark.png")
    lockup(1200, NAVY).save(OUT / "logo-lockup-light.png")
    print("wrote", ", ".join(sorted(path.name for path in OUT.glob("*"))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
