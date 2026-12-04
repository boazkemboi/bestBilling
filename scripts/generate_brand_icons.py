"""Generate BestAllies-branded PWA/favicon icons from the shared logo.

Run from the project root (pip install cairosvg pillow). Writes PNG/ICO files only.
The logo (core/static/core/images/logo.svg) is a copy of the BestAllies logo; keep it identical across projects.
"""
import io
from pathlib import Path

import cairosvg
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
LOGO = ROOT / "core/static/core/images/logo.svg"
ICON_DIR = ROOT / "core/static/core/pwa/icons"
FAVICON = ROOT / "core/static/core/images/favicon.ico"
BG = (45, 45, 57, 255)  # #2d2d39


def logo_img(width):
    png = cairosvg.svg2png(url=str(LOGO), output_width=width)
    return Image.open(io.BytesIO(png)).convert("RGBA")


def tile(size, fraction):
    logo = logo_img(round(size * fraction))
    canvas = Image.new("RGBA", (size, size), BG)
    canvas.alpha_composite(logo, ((size - logo.width) // 2, (size - logo.height) // 2))
    return canvas.convert("RGB")


ICON_DIR.mkdir(parents=True, exist_ok=True)
for size in (192, 512):
    tile(size, 0.66).save(ICON_DIR / f"icon-{size}.png", "PNG", optimize=True)            # any
    tile(size, 0.52).save(ICON_DIR / f"icon-maskable-{size}.png", "PNG", optimize=True)   # maskable
tile(180, 0.66).save(ICON_DIR / "apple-touch-icon.png", "PNG", optimize=True)

# Multi-size favicon: logo on transparent background
base = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
lg = logo_img(236)
base.alpha_composite(lg, ((256 - lg.width) // 2, (256 - lg.height) // 2))
FAVICON.parent.mkdir(parents=True, exist_ok=True)
base.save(FAVICON, format="ICO", sizes=[(16, 16), (32, 32), (48, 48)])
print("done")
