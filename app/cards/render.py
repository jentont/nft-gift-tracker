from functools import lru_cache
from io import BytesIO
from math import hypot
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from app.db.models import Gift

WIDTH, HEIGHT = 900, 600


@lru_cache(maxsize=32)
def load_font(size: int, bold: bool, path: str | None):
    filename = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    candidates = (path, filename, str(Path("C:/Windows/Fonts") / ("arialbd.ttf" if bold else "arial.ttf")))
    for name in candidates:
        if name:
            try:
                return ImageFont.truetype(name, size)
            except OSError:
                continue
    return ImageFont.load_default(size=size)


def palette(value: int) -> tuple[int, int, int]:
    return value >> 16 & 255, value >> 8 & 255, value & 255


def render(gift: Gift, font_path: str | None = None) -> bytes:
    center = palette(gift.colors.get("center", 0x757BF1))
    edge = palette(gift.colors.get("edge", 0x242340))
    pattern = palette(gift.colors.get("pattern", 0xD5D5F5))

    preview = Image.new("RGB", (90, 60))
    pixels = []
    for y in range(60):
        for x in range(90):
            t = min(hypot((x - 24) / 77, (y - 14) / 58), 1)
            pixels.append(tuple(round(a * (1 - t) + b * t) for a, b in zip(center, edge)))
    preview.putdata(pixels)
    image = preview.resize((WIDTH, HEIGHT), Image.Resampling.BICUBIC).convert("RGBA")
    overlay = Image.new("RGBA", image.size)
    draw = ImageDraw.Draw(overlay)
    for x in range(30, WIDTH, 34):
        for y in range(33, HEIGHT, 34):
            draw.ellipse((x, y, x + 3, y + 3), fill=(*pattern, 65))

    draw.rounded_rectangle((24, 24, 875, 575), radius=30, outline=(255, 255, 255, 90), width=2)
    draw.rounded_rectangle((47, 47, 852, 552), radius=24, fill=(8, 10, 22, 185))
    image = Image.alpha_composite(image, overlay)
    draw = ImageDraw.Draw(image)

    def label(text: str, x: int, y: int, size: int, width: int, bold=False, fill="#ffffff"):
        text = " ".join(text.split())
        font = load_font(size, bold, font_path)
        while draw.textlength(text, font=font) > width and len(text) > 1:
            text = text.rstrip("…")[:-1] + "…"
        draw.text((x, y), text, font=font, anchor="lt", fill=fill)

    label(gift.title, 76, 80, 38, 748, True)
    label(f"#{gift.number}", 72, 140, 90, 750, True)
    attrs = (
        ("Модель", gift.model, gift.model_rarity),
        ("Фон", gift.backdrop, gift.backdrop_rarity),
        ("Символ", gift.symbol, gift.symbol_rarity),
    )
    for index, (name, value, rarity) in enumerate(attrs):
        y = 266 + index * 75
        draw.line((76, y, 824, y), fill="#837e9c", width=1)
        label(name, 76, y + 17, 25, 157, fill="#dedbea")
        label(value, 245, y + 14, 31, 448, True)
        if rarity is not None:
            label(f"{rarity:g}%", 715, y + 16, 25, 109, fill="#dedbea")
    if gift.owner:
        label(f"Владелец · {gift.owner}", 76, 500, 20, 748, fill="#dedbea")

    output = BytesIO()
    image.convert("RGB").save(output, "PNG", optimize=True)
    return output.getvalue()
