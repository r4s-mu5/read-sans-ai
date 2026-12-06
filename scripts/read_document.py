#!/usr/bin/env python3
"""Read a local PDF or raster image with Poppler and Tesseract."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from dataclasses import dataclass
from functools import lru_cache, partial
from io import StringIO
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

from ocr_cache import load_words, run_tool


def page_interval(value, count):
    if value is None:
        return range(1, count + 1)
    match = re.fullmatch(r"([0-9]+)(?:-([0-9]+))?", value)
    if not match:
        raise ValueError("Use one page number or an inclusive range, such as 2-3.")
    start = int(match[1])
    end = int(match[2] or match[1])
    if not 1 <= start <= end <= count:
        raise ValueError(f"Selected pages must be in ascending order between 1 and {count}.")
    return range(start, end + 1)


def identify_input(path):
    with path.open("rb") as stream:
        header = stream.read(1024)
        if header.startswith(b"\xff\xd8\xff"):
            return "jpeg"
        if header.startswith(b"\x89PNG\r\n\x1a\n"):
            stream.seek(8)
            while True:
                chunk = stream.read(8)
                if len(chunk) != 8:
                    raise ValueError("Incomplete PNG header.")
                kind = chunk[4:]
                if kind == b"acTL":
                    raise ValueError("Animated PNG is unsupported. Supply a single frame.")
                if kind == b"IDAT":
                    return "image"
                stream.seek(int.from_bytes(chunk[:4], "big") + 4, os.SEEK_CUR)
        if header.startswith(b"%PDF-"):
            return "pdf"
    raise ValueError("Unsupported input. Supply a PDF, single-frame PNG, or JPEG.")


def jpeg_needs_orientation(path):
    """Check JPEG EXIF without requiring an image decoder for ordinary inputs."""
    with path.open("rb") as stream:
        stream.seek(2)  # Skip the Start of Image marker.
        while stream.read(1) == b"\xff":
            marker = stream.read(1)
            while marker == b"\xff":
                marker = stream.read(1)
            if marker in (b"", b"\xda", b"\xd9"):
                break
            length = int.from_bytes(stream.read(2), "big")
            if length < 2:
                break
            if marker != b"\xe1":
                stream.seek(length - 2, os.SEEK_CUR)
                continue
            segment = stream.read(length - 2)
            if segment.startswith(b"Exif\0\0"):
                return exif_orientation(segment[6:]) in range(2, 9)
    return False


def exif_orientation(tiff):
    order = {b"II": "little", b"MM": "big"}.get(tiff[:2])
    if order is None or len(tiff) < 8 or int.from_bytes(tiff[2:4], order) != 42:
        return None
    directory = int.from_bytes(tiff[4:8], order)
    count = int.from_bytes(tiff[directory:directory + 2], order)
    start = directory + 2
    end = min(start + 12 * count, len(tiff) - 11)
    for offset in range(start, end, 12):
        entry = tiff[offset:offset + 12]
        if (int.from_bytes(entry[:2], order) == 0x0112
                and int.from_bytes(entry[2:4], order) == 3
                and int.from_bytes(entry[4:8], order) == 1):
            return int.from_bytes(entry[8:10], order)
    return None


def upright_jpeg(path, destination):
    try:
        from PIL import Image, ImageOps
    except ImportError as error:
        raise ValueError("Install Pillow to read JPEGs with EXIF rotation or reflection.") from error
    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source)
        if image.mode not in ("L", "RGB"):
            image = image.convert("RGB")
        dpi = source.info.get("dpi")
        if dpi is not None and source.getexif().get(274) in (5, 6, 7, 8):
            dpi = dpi[::-1]
        image.save(destination, dpi=dpi)
    return destination


def retain_image(source, destination):
    try:
        output = destination.open("xb")
    except FileExistsError as error:
        raise ValueError(f"Output already exists: {destination}") from error
    try:
        with output, source.open("rb") as image:
            shutil.copyfileobj(image, output)
    except BaseException:
        destination.unlink(missing_ok=True)
        raise


def render_page(path, page, dpi, prefix, rasterizer="pdftoppm"):
    run_tool([rasterizer, "-f", str(page), "-l", str(page),
              "-r", str(dpi), "-cropbox", "-gray", "-png", "-singlefile",
              str(path), str(prefix)])
    return prefix.with_suffix(".png")


@dataclass
class Search:
    phrase: str
    query: str | list[str]
    output: StringIO | None
    found: int = 0


def prepare_searches(phrases, literal):
    from find_passage import tokens

    searches = []
    for phrase in phrases:
        query = phrase if literal else tokens(phrase)
        if literal and not phrase.strip():
            raise ValueError("--find with --literal requires non-whitespace text.")
        if not literal and (not query or len(query) > 100):
            raise ValueError("--find needs between 1 and 100 searchable words.")
        searches.append(Search(phrase, query, StringIO() if len(phrases) > 1 else None))
    return searches


def read_document(path, selection, language, render_dir=None, find=None,
                  context=1, max_matches=5, crop_dir=None, cache_dir=None, dpi=None,
                  reference_font=None, literal=False, region=None):
    phrases = [find] if isinstance(find, str) else find
    if literal and not phrases:
        raise ValueError("--literal requires --find.")
    if region is not None:
        from page_region import crop_region, parse_region
        region = parse_region(region)
    input_type = identify_input(path)
    is_pdf = input_type == "pdf"
    if reference_font is not None and not is_pdf:
        raise ValueError("--reference-font requires a PDF.")
    if dpi is not None and (not is_pdf or not 72 <= dpi <= 600):
        raise ValueError("--dpi requires a PDF and a resolution between 72 and 600.")
    if phrases:
        if not 0 <= context <= 5 or not 1 <= max_matches <= 100:
            raise ValueError("Use 0–5 context lines and 1–100 matches.")
        searches = prepare_searches(phrases, literal)
        if crop_dir is not None:
            crop_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    else:
        searches = []
    if searches:
        from find_passage import parse_lines, report_page_matches
    if render_dir is not None and not is_pdf:
        raise ValueError("--render-dir applies to PDF input.")
    count = 1
    if is_pdf:
        info = run_tool(["pdfinfo", str(path)])
        match = re.search(r"^Pages:\s+(\d+)\s*$", info, re.MULTILINE)
        if not match:
            raise ValueError("Could not determine the PDF page count.")
        count = int(match[1])
    pages = page_interval(selection, count)
    if render_dir is not None:
        render_dir.mkdir(parents=True, exist_ok=True)
        for page in pages:
            target = render_dir / f"page-{page}.png"
            if os.path.lexists(target):
                raise ValueError(f"Output already exists: {target}")
    with ExitStack() as stack:
        workdir = stack.enter_context(tempfile.TemporaryDirectory(prefix="read-document-"))
        reader = None
        if reference_font is not None and region is None:
            try:
                from font_reader import FontReader
            except ImportError as error:
                raise ValueError("Install PyMuPDF, fonttools, numpy and Pillow for --reference-font.") from error
            reader = FontReader(path, reference_font)
            stack.callback(reader.close)
        source_image = path
        if input_type == "jpeg" and jpeg_needs_orientation(path):
            source_image = upright_jpeg(path, Path(workdir) / "upright.png")
        resolution = dpi or 300
        prefix = Path(workdir) / "page"
        # Cairo retained more detail for the region OCR fixtures.
        rasterizer = "pdftocairo" if region is not None else "pdftoppm"
        for page in pages:
            image_path = source_image
            tsv = reader.page_tsv(page, resolution) if reader else None
            if reader:
                method = "font matching" if tsv is not None else "OCR fallback"
                print(f"[Page {page}] {method}", file=sys.stderr)
            elif reference_font is not None:
                print(f"[Page {page}] OCR fallback for selected region", file=sys.stderr)
            lazy_render = None
            if is_pdf and (tsv is None or render_dir is not None):
                image_path = render_page(path, page, resolution, prefix, rasterizer)
                if render_dir is not None:
                    retain_image(image_path, render_dir / f"page-{page}.png")
            elif is_pdf and crop_dir is not None:
                image_path = None
                lazy_render = lru_cache(maxsize=1)(partial(render_page, path, page, resolution, prefix))
            if region is not None:
                image_path = crop_region(image_path, Path(workdir) / "region.png", region)
            if searches:
                if tsv is None:
                    tsv = load_words(image_path, language, page, cache_dir)
                lines = parse_lines(tsv)
                for number, search in enumerate(searches, 1):
                    if search.found == max_matches:
                        continue
                    crop_prefix = f"query-{number}-" if search.output is not None else ""
                    search.found += report_page_matches(
                        lines, search.query, context, max_matches - search.found,
                        image_path, page, crop_dir, literal=literal, lazy_render=lazy_render,
                        output=search.output, crop_prefix=crop_prefix,
                    )
                    if search.found == max_matches:
                        print(f"Stopped at the match limit ({max_matches}).", file=search.output)
                if all(search.found == max_matches for search in searches):
                    break
                continue
            if tsv is None:
                content = run_tool(["tesseract", str(image_path), "stdout", "-l", language])
            else:
                from find_passage import parse_lines
                content = "\n".join(" ".join(word.text for word in words)
                                    for _, words in parse_lines(tsv))
            print(f"[Page {page}]")
            print(content.rstrip())
    for number, search in enumerate(searches, 1):
        if search.output is not None:
            print(f"[Query {number}] {json.dumps(search.phrase, ensure_ascii=False)}")
            print(search.output.getvalue(), end="")
        if not search.found:
            outcome = "No literal matches" if literal else "No matching words"
            print(f"{outcome} on the selected pages. Recognition errors can hide "
                  "a visible passage. Inspect the page or try a shorter phrase.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path, help="Local PDF or single-page raster image")
    parser.add_argument("--pages", help="One page or an inclusive range, such as 2-3")
    parser.add_argument("--language", default="eng", help="Installed Tesseract language code(s)")
    parser.add_argument("--render-dir", type=Path, help="Retain PDF page-N.png images here")
    parser.add_argument("--find", action="append",
                        help="Find a word or phrase. Repeat to search several phrases in one pass")
    parser.add_argument("--literal", action="store_true",
                        help="Match case, accents, and punctuation with --find")
    parser.add_argument("--region", metavar="LEFT,TOP,RIGHT,BOTTOM",
                        help="Read a rectangle in 0–100%% coordinates from the top left "
                             "of the displayed page")
    parser.add_argument("--context", type=int, help="Neighboring lines per side (default 1)")
    parser.add_argument("--max-matches", type=int, help="Maximum matches per query (default 5)")
    parser.add_argument("--crop-dir", type=Path, help="Save a padded PNG for each search match")
    parser.add_argument("--cache-dir", type=Path, help="Reuse local OCR for phrase searches")
    parser.add_argument("--dpi", type=int, help="PDF render resolution, 72–600 (default 300)")
    parser.add_argument("--reference-font", type=Path, metavar="TTF_OR_DIR",
                        help="Use a labelled Sans AI template TTF or its local fonts directory")
    args = parser.parse_args()
    if args.find is None and any(v is not None for v in (args.context, args.max_matches, args.crop_dir, args.cache_dir)):
        parser.error("--context, --max-matches, --crop-dir and --cache-dir require --find")
    if args.literal and args.find is None:
        parser.error("--literal requires --find")
    try:
        read_document(args.file.resolve(), args.pages, args.language, args.render_dir, args.find,
                      1 if args.context is None else args.context,
                      5 if args.max_matches is None else args.max_matches, args.crop_dir,
                      args.cache_dir, args.dpi, args.reference_font,
                      literal=args.literal, region=args.region)
    except (OSError, ValueError) as error:
        parser.exit(1, f"read_document: {error}\n")


if __name__ == "__main__":
    main()
