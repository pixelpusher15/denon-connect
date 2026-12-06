"""Draw the integration's brand images: Denon's wordmark over a spaced CONNECT.

The square icon stacks the two; the landscape logo puts them side by side with a thin divider.
The CONNECT mark is the same one JVC Connect uses under JVC's wordmark.
Denon's wordmark comes from Home Assistant's brand images for the core denonavr integration:
black for the light images, white for the dark ones.
Home Assistant (2026.10 and later) serves custom integrations' images from their brand/ folder.

Needs Pillow; CONNECT is set in Windows' Segoe UI Semibold:
    python -I tools/brand.py [out_dir]
"""

from __future__ import annotations

import io
import sys
import urllib.request
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

DEFAULT_OUT = Path(__file__).resolve().parents[1] / "custom_components/denon_connect/brand"
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUT
WORDMARK_URL = {
    False: "https://brands.home-assistant.io/denonavr/logo@2x.png",
    True: "https://brands.home-assistant.io/denonavr/dark_logo@2x.png",
}
FONT = "C:/Windows/Fonts/seguisb.ttf"
TEXT = {False: (52, 58, 70), True: (236, 238, 242)}
DIVIDER = {False: (200, 204, 212), True: (90, 96, 110)}


def fetch_wordmark(dark: bool) -> Image.Image:
    request = urllib.request.Request(WORDMARK_URL[dark], headers={"User-Agent": "brand-script/1.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        img = Image.open(io.BytesIO(response.read())).convert("RGBA")
    return img.crop(img.getchannel("A").getbbox())


def connect(dark: bool, height: int = 192) -> Image.Image:
    """CONNECT in spaced capitals, drawn large and trimmed."""
    font = ImageFont.truetype(FONT, height)
    advances = [font.getlength(c) + height * 0.16 for c in "CONNECT"]
    img = Image.new("RGBA", (round(sum(advances)) + height, round(height * 1.6)))
    draw = ImageDraw.Draw(img)
    x = 0.0
    for char, advance in zip("CONNECT", advances, strict=True):
        draw.text((x, img.height / 2), char, font=font, fill=(*TEXT[dark], 255), anchor="lm")
        x += advance
    return img.crop(img.getbbox())


def fit_width(img: Image.Image, width: int) -> Image.Image:
    return img.resize((width, round(img.height * width / img.width)), Image.LANCZOS)


def fit_height(img: Image.Image, height: int) -> Image.Image:
    return img.resize((round(img.width * height / img.height), height), Image.LANCZOS)


def icon(word: Image.Image, dark: bool, size: int) -> Image.Image:
    inner = size - 2 * round(size * 0.04)
    top = fit_width(word, inner)
    bottom = fit_width(connect(dark), inner)
    gap = round(size * 0.07)
    img = Image.new("RGBA", (size, size))
    y = (size - top.height - gap - bottom.height) // 2
    img.alpha_composite(top, ((size - top.width) // 2, y))
    img.alpha_composite(bottom, ((size - bottom.width) // 2, y + top.height + gap))
    return img


def logo(word: Image.Image, dark: bool, height: int) -> Image.Image:
    left = fit_height(word, round(height * 0.7))
    right = fit_height(connect(dark), round(height * 0.32))
    gap = round(height * 0.35)
    rule = max(2, round(height / 48))
    img = Image.new("RGBA", (left.width + 2 * gap + rule + right.width, height))
    img.alpha_composite(left, (0, (height - left.height) // 2))
    x = left.width + gap
    ImageDraw.Draw(img).rectangle(
        (x, height * 0.1, x + rule - 1, height * 0.9), fill=(*DIVIDER[dark], 255)
    )
    img.alpha_composite(right, (x + rule + gap, (height - right.height) // 2))
    return img


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for dark in (False, True):
        word = fetch_wordmark(dark)
        prefix = "dark_" if dark else ""
        icon(word, dark, 256).save(OUT / f"{prefix}icon.png", optimize=True)
        icon(word, dark, 512).save(OUT / f"{prefix}icon@2x.png", optimize=True)
        logo(word, dark, 128).save(OUT / f"{prefix}logo.png", optimize=True)
        logo(word, dark, 256).save(OUT / f"{prefix}logo@2x.png", optimize=True)
    print(f"Wrote {OUT}")


if __name__ == "__main__":
    main()
