"""Select a rectangular portion of a displayed page for OCR."""

from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR, localcontext
from math import ceil, floor


def parse_region(value):
    message = "Use --region LEFT,TOP,RIGHT,BOTTOM with percentages between 0 and 100."
    parts = value.split(",")
    if len(parts) != 4:
        raise ValueError(message)
    try:
        edges = tuple(Decimal(part) for part in parts)
    except InvalidOperation as error:
        raise ValueError(message) from error
    if not all(edge.is_finite() and 0 <= edge <= 100 for edge in edges):
        raise ValueError(message)
    left, top, right, bottom = edges
    if left >= right or top >= bottom:
        raise ValueError("--region requires LEFT < RIGHT and TOP < BOTTOM.")
    return edges


def crop_region(image_path, destination, region):
    try:
        from PIL import Image, ImageOps
    except ImportError as error:
        raise ValueError("Install Pillow to use --region.") from error

    with Image.open(image_path) as source:
        image = ImageOps.exif_transpose(source)
        left, top, right, bottom = region
        # Round intermediate decimal arithmetic outward as well, so even a
        # region smaller than one pixel keeps every pixel it intersects.
        with localcontext() as rounding:
            rounding.rounding = ROUND_FLOOR
            x0, y0 = floor(image.width * left / 100), floor(image.height * top / 100)
            rounding.rounding = ROUND_CEILING
            x1, y1 = ceil(image.width * right / 100), ceil(image.height * bottom / 100)
        dpi = source.info.get("dpi")
        if dpi is not None and source.getexif().get(274) in (5, 6, 7, 8):
            dpi = dpi[::-1]
        crop = image.crop((x0, y0, x1, y1))
        if crop.mode == "CMYK":
            crop = crop.convert("RGB")
        crop.save(destination, dpi=dpi)
    return destination
