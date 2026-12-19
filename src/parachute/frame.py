"""Turning a screenshot into what the model is allowed to see."""

from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass

from PIL import Image, ImageDraw

from .backends.base import WindowInfo
from .text import fold


@dataclass(frozen=True)
class Frame:
    png: bytes
    width: int  # size of the image the model sees
    height: int
    scale: float  # sent_pixels / real_pixels; real = sent / scale
    masked: int  # how many regions were blacked out
    sha256: str
    media_type: str = "image/png"


def mask(img: Image.Image, windows: list[WindowInfo], exclude: tuple[str, ...]) -> tuple[Image.Image, int]:
    """Black out every window whose class or title matches ``exclude``.

    The whole rectangle is blacked out regardless of stacking order, so a
    password manager is hidden even when something is drawn over part of it.
    """
    if not exclude:
        return img, 0
    needles = [fold(e) for e in exclude if e]
    out = img.copy()
    draw = ImageDraw.Draw(out)
    n = 0
    for w in windows:
        hay = fold(w.wm_class + " " + w.title)
        if any(nd in hay for nd in needles):
            draw.rectangle([w.x, w.y, w.x + w.w, w.y + w.h], fill=(0, 0, 0))
            n += 1
    return out, n


def encode(img: Image.Image, max_side: int = 1024, masked: int = 0, fmt: str = "jpeg", quality: int = 80) -> Frame:
    """Downscale and compress a frame. JPEG is several times smaller and faster to
    encode than PNG, which is most of the upload time on a screenshot-per-step loop."""
    scale = 1.0
    w, h = img.size
    if max(w, h) > max_side:
        scale = max_side / max(w, h)
        # BILINEAR via reducing_gap is much faster than LANCZOS and is plenty for UI text
        img = img.resize((round(w * scale), round(h * scale)), Image.BILINEAR)
    buf = io.BytesIO()
    if fmt == "png":
        img.save(buf, "PNG")
        media = "image/png"
    else:
        img.convert("RGB").save(buf, "JPEG", quality=quality)
        media = "image/jpeg"
    data = buf.getvalue()
    return Frame(data, img.width, img.height, scale, masked, hashlib.sha256(data).hexdigest(), media)


def crop_around(img: Image.Image, x: int, y: int, radius: int = 120) -> bytes:
    """A crop with a crosshair where the pointer will land, for the human."""
    box = (max(0, x - radius), max(0, y - radius), min(img.width, x + radius), min(img.height, y + radius))
    c = img.crop(box).copy()
    d = ImageDraw.Draw(c)
    cx, cy = x - box[0], y - box[1]
    d.line([cx - 12, cy, cx + 12, cy], fill=(255, 0, 0), width=2)
    d.line([cx, cy - 12, cx, cy + 12], fill=(255, 0, 0), width=2)
    buf = io.BytesIO()
    c.save(buf, "PNG")
    return buf.getvalue()
