#!/usr/bin/env python3
"""Read a local PDF or raster image with Poppler and Tesseract."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


def run_tool(args):
    try:
        result = subprocess.run(
            args, capture_output=True, env={**os.environ, "LC_ALL": "C"}
        )
    except FileNotFoundError as error:
        raise ValueError(f"Missing command {args[0]}. Install its package and retry.") from error
    if result.returncode:
        detail = result.stderr.decode("utf-8", "replace").strip()
        raise ValueError(f"{args[0]} failed: {detail or result.returncode}")
    return result.stdout.decode("utf-8", "replace")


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


def read_document(path, selection, language, render_dir=None):
    is_pdf = identify_input(path) == "pdf"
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
                          "-r", "300", "-gray", "-png", "-singlefile", str(path), str(prefix)])
                image_path = prefix.with_suffix(".png")
                if render_dir is not None:
                    retain_image(image_path, render_dir / f"page-{page}.png")
            content = run_tool(["tesseract", str(image_path), "stdout", "-l", language])
            print(f"[Page {page}]")
            print(content.rstrip())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path, help="Local PDF or single-page raster image")
    parser.add_argument("--pages", help="One page or an inclusive range, such as 2-3")
    parser.add_argument("--language", default="eng", help="Installed Tesseract language code(s)")
    parser.add_argument("--render-dir", type=Path, help="Retain PDF page-N.png images here")
    args = parser.parse_args()
    try:
        read_document(args.file.resolve(), args.pages, args.language, args.render_dir)
    except (OSError, ValueError) as error:
        parser.exit(1, f"read_document: {error}\n")


if __name__ == "__main__":
    main()
