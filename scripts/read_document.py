#!/usr/bin/env python3
"""Read a local PDF or raster image with Poppler and Tesseract."""
import argparse
import os
from pathlib import Path
import re
import shutil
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
            return "image"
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


def read_document(path, selection, language, render_dir=None, find=None,
                  context=1, max_matches=5, crop_dir=None, cache_dir=None, dpi=None):
    is_pdf = identify_input(path) == "pdf"
    if dpi is not None and (not is_pdf or not 72 <= dpi <= 600):
        raise ValueError("--dpi requires a PDF and a resolution between 72 and 600.")
    if find is not None:
        from find_passage import report_matches, tokens
        query = tokens(find)
        if not query or len(query) > 100:
            raise ValueError("--find needs between 1 and 100 searchable words.")
        if not 0 <= context <= 5 or not 1 <= max_matches <= 100:
            raise ValueError("Use 0–5 context lines and 1–100 matches.")
        if crop_dir is not None:
            crop_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    found = 0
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
    with tempfile.TemporaryDirectory(prefix="read-document-") as workdir:
        for page in pages:
            image_path = path
            if is_pdf:
                prefix = Path(workdir) / "page"
                run_tool(["pdftoppm", "-f", str(page), "-l", str(page),
                          "-r", str(dpi or 300), "-gray", "-png", "-singlefile", str(path), str(prefix)])
                image_path = prefix.with_suffix(".png")
                if render_dir is not None:
                    retain_image(image_path, render_dir / f"page-{page}.png")
            if find is not None:
                tsv = load_words(image_path, language, page, cache_dir)
                found += report_matches(tsv, query, context, max_matches - found,
                                        image_path, page, crop_dir)
                if found == max_matches:
                    print(f"Stopped at the match limit ({max_matches}).")
                    break
                continue
            content = run_tool(["tesseract", str(image_path), "stdout", "-l", language])
            print(f"[Page {page}]")
            print(content.rstrip())
    if find is not None and not found:
        print("No matching OCR words on the selected pages. Recognition errors can hide "
              "a visible passage. Inspect the page or try a shorter phrase.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path, help="Local PDF or single-page raster image")
    parser.add_argument("--pages", help="One page or an inclusive range, such as 2-3")
    parser.add_argument("--language", default="eng", help="Installed Tesseract language code(s)")
    parser.add_argument("--render-dir", type=Path, help="Retain PDF page-N.png images here")
    parser.add_argument("--find", help="Find a case- and accent-insensitive word or phrase")
    parser.add_argument("--context", type=int, help="Neighboring OCR lines per side (default 1)")
    parser.add_argument("--max-matches", type=int, help="Maximum matches in total (default 5)")
    parser.add_argument("--crop-dir", type=Path, help="Save a padded PNG for each search match")
    parser.add_argument("--cache-dir", type=Path, help="Reuse local OCR for phrase searches")
    parser.add_argument("--dpi", type=int, help="PDF render resolution, 72–600 (default 300)")
    args = parser.parse_args()
    if args.find is None and any(v is not None for v in (args.context, args.max_matches, args.crop_dir, args.cache_dir)):
        parser.error("--context, --max-matches, --crop-dir and --cache-dir require --find")
    try:
        read_document(args.file.resolve(), args.pages, args.language, args.render_dir, args.find,
                      1 if args.context is None else args.context,
                      5 if args.max_matches is None else args.max_matches, args.crop_dir,
                      args.cache_dir, args.dpi)
    except (OSError, ValueError) as error:
        parser.exit(1, f"read_document: {error}\n")


if __name__ == "__main__":
    main()
