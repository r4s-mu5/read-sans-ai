"""Measure recovery on page 2 against native extraction and plain OCR."""

import argparse
import hashlib
from pathlib import Path
import re
import subprocess
import sys
import tempfile

import pymupdf

from make_fixtures import HERE


EXACT_FIELDS = {
    "names": ("MÁRA", "ELI"),
    "quotes": (
        "“6:45.”",
        "“Leave it where the tide can’t reach.”",
        "“You said that last time.”",
    ),
    "dates": ("17 May 2024",),
}


def normalize(text):
    text = re.sub(r"^\[Page 2\]\s*\n", "", text.strip())
    return " ".join(text.split())


def edit_distance(reference, candidate):
    row = list(range(len(candidate) + 1))
    for index, expected in enumerate(reference, start=1):
        next_row = [index]
        for offset, actual in enumerate(candidate, start=1):
            next_row.append(
                min(
                    row[offset] + 1,
                    next_row[-1] + 1,
                    row[offset - 1] + (expected != actual),
                )
            )
        row = next_row
    return row[-1]


def score(reference, actual):
    actual = normalize(actual)
    errors = edit_distance(reference, actual)
    counts = []
    for tokens in EXACT_FIELDS.values():
        hits = sum(
            bool(re.search(rf"(?<!\w){re.escape(token)}(?!\w)", actual))
            for token in tokens
        )
        counts.append(f"{hits}/{len(tokens)}")
    return f"{100 * errors / len(reference):.2f}% | " + " | ".join(counts)


def run_command(command):
    return subprocess.run(command, check=True, capture_output=True, encoding="utf-8").stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reader", type=Path, default=HERE.parent / "scripts" / "read_document.py")
    parser.add_argument("--fixtures", type=Path, default=HERE / "generated")
    args = parser.parse_args()
    reference = normalize((HERE / "scene.txt").read_text(encoding="utf-8"))
    rows = []
    digest = {}
    underlying = {}
    with tempfile.TemporaryDirectory() as temporary:
        image = Path(temporary) / "page.png"
        for label in ("a", "b"):
            fixture = args.fixtures / f"synthetic-{label}.pdf"
            with pymupdf.open(fixture) as document:
                page = document[1]
                native = page.get_text()
                pixmap = page.get_pixmap(dpi=300, colorspace=pymupdf.csRGB, alpha=False)
                digest[label] = hashlib.sha256(pixmap.samples).hexdigest()
                underlying[label] = native
                pixmap.save(image)
            ocr = run_command(["tesseract", str(image), "stdout", "-l", "eng"])
            recovered = run_command(
                [sys.executable, str(args.reader), str(fixture), "--pages", "2"]
            )
            for method, actual in [
                ("Native PDF text", native),
                ("Plain Tesseract", ocr),
                ("read_document.py", recovered),
            ]:
                rows.append(f"| {label.upper()} | {method} | {score(reference, actual)} |")
    if digest["a"] != digest["b"]:
        raise RuntimeError("The fixtures render differently")
    if underlying["a"] == underlying["b"] or any(
        normalize(text) == reference for text in underlying.values()
    ):
        raise RuntimeError("The fixtures need distinct and incorrect native text")
    print(f"Identical page 2 RGB raster SHA-256 at 300 DPI: `{digest['a']}`\n")
    print("| Fixture | Method | CER | Exact names | Exact quotes | Exact dates |")
    print("| --- | --- | ---: | ---: | ---: | ---: |")
    print("\n".join(rows))


if __name__ == "__main__":
    main()
