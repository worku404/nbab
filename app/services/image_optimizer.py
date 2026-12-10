from __future__ import annotations

from io import BytesIO
from typing import Literal

from PIL import Image, ImageOps, UnidentifiedImageError


CoverVariant = Literal["display", "thumb"]
COVER_VARIANT_OPTIONS: dict[CoverVariant, tuple[tuple[int, int], int]] = {
    "display": ((640, 840), 78),
    "thumb": ((240, 320), 72),
}
MAX_COVER_PIXELS = 40_000_000


class ImageOptimizationError(ValueError):
    """Raised when an uploaded or stored cover cannot be safely optimized."""


def optimize_cover_image(image_bytes: bytes, variant: CoverVariant) -> bytes:
    """Convert a cover to a correctly oriented, bounded-size WebP image."""
    if not isinstance(image_bytes, bytes) or not image_bytes:
        raise ImageOptimizationError("Cover image is empty.")
    if variant not in COVER_VARIANT_OPTIONS:
        raise ImageOptimizationError("Unsupported cover image size.")

    max_size, quality = COVER_VARIANT_OPTIONS[variant]
    try:
        with Image.open(BytesIO(image_bytes)) as source:
            if source.format not in {"JPEG", "PNG", "WEBP"}:
                raise ImageOptimizationError("Use a valid PNG, JPEG, or WebP image.")
            if source.width * source.height > MAX_COVER_PIXELS:
                raise ImageOptimizationError("Cover image dimensions are too large.")

            oriented = ImageOps.exif_transpose(source)
            if "A" in oriented.getbands() or "transparency" in oriented.info:
                image = oriented.convert("RGBA")
            else:
                image = oriented.convert("RGB")
            image.thumbnail(max_size, Image.Resampling.LANCZOS)

            output = BytesIO()
            image.save(output, format="WEBP", quality=quality, method=5)
            return output.getvalue()
    except ImageOptimizationError:
        raise
    except (Image.DecompressionBombError, UnidentifiedImageError, OSError, ValueError) as exc:
        raise ImageOptimizationError("Cover image could not be decoded safely.") from exc


def optimize_cover_variants(image_bytes: bytes) -> dict[CoverVariant, bytes]:
    """Build both the page-cover and compact-card versions of one image."""
    return {
        "display": optimize_cover_image(image_bytes, "display"),
        "thumb": optimize_cover_image(image_bytes, "thumb"),
    }
