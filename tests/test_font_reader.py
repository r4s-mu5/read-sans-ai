"""Exercise the reference-font mode with a generated font and deceptive PDF text."""

from importlib.util import find_spec
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from test_find import READER


def build_font(path, labels):
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    # Original block-letter outlines in a 1000-unit em.
    outlines = {
        ".notdef": (),
        "gap": (),
        "crossbar": ((60, 700), (540, 700), (540, 580), (365, 580),
                     (365, 0), (235, 0), (235, 580), (60, 580)),
        "threebars": ((80, 700), (525, 700), (525, 580), (210, 580), (210, 420),
                      (480, 420), (480, 305), (210, 305), (210, 120), (525, 120),
                      (525, 0), (80, 0)),
        "foot": ((90, 700), (225, 700), (225, 130), (530, 130), (530, 0), (90, 0)),
    }
    glyphs = {}
    widths = {}
    for name, contour in outlines.items():
        pen = TTGlyphPen(None)
        if contour:
            pen.moveTo(contour[0])
            for point in contour[1:]:
                pen.lineTo(point)
            pen.closePath()
        glyphs[name] = pen.glyph()
        widths[name] = (300 if name == "gap" else 600, contour[0][0] if contour else 0)

    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder(list(glyphs))
    builder.setupCharacterMap(dict(zip(map(ord, labels), list(glyphs)[1:])))
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics(widths)
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({
        "familyName": "Original Reader Test",
        "styleName": "Regular",
        "psName": "OriginalReaderTest",
        "fullName": "OriginalReaderTest",
    })
    builder.setupOS2(sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200)
    builder.setupPost()
    builder.save(path)


def write_protected_pdf(path, embedded_font):
    import fitz

    with fitz.open() as document:
        for clip in (False, True):
            page = document.new_page(width=420, height=210)
            page.insert_font(fontname="Scrambled", fontfile=str(embedded_font))
            page.insert_text((40, 65), "XYZ ZYX", fontname="Scrambled", fontsize=36)
            page.insert_text((40, 150), "XYZZ", fontname="Scrambled", fontsize=36)
            if clip:
                # The underlying text operators stay the same. A clipping path
                # makes the second line invisible without painting over it.
                first_stream, second_stream = page.get_contents()
                document.update_stream(
                    first_stream,
                    b"q 0 100 420 110 re W n\n" + document.xref_stream(first_stream),
                )
                document.update_stream(second_stream, document.xref_stream(second_stream) + b"\nQ")
        # A renderer places these glyphs left to right even though the PDF
        # stream paints them out of order and includes an invisible decoy.
        shuffled = document.new_page(width=420, height=210)
        shuffled.insert_font(fontname="Scrambled", fontfile=str(embedded_font))
        for index in (2, 0, 3, 1):
            shuffled.insert_text((40 + 21.6 * index, 65), "XYZZ"[index],
                                 fontname="Scrambled", fontsize=36)
        shuffled.insert_text((40, 150), "ZZZ", fontname="Scrambled",
                             fontsize=36, render_mode=3)
        document.save(path)


@unittest.skipUnless(
    all(find_spec(name) for name in ("fitz", "fontTools", "numpy", "PIL")),
    "Reference-font dependencies are unavailable",
)
@unittest.skipUnless(shutil.which("pdfinfo"), "pdfinfo is unavailable")
class FontReaderTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reader font ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.reference = self.root / "reference.ttf"
        embedded_font = self.root / "embedded.ttf"
        self.pdf = self.root / "scrambled.pdf"
        build_font(self.reference, " TEL")
        build_font(embedded_font, " XYZ")
        write_protected_pdf(self.pdf, embedded_font)

    def run_reader(self, *args, reference=True):
        font_args = ("--reference-font", str(self.reference)) if reference else ()
        return subprocess.run(
            [sys.executable, str(READER), str(self.pdf), *font_args, *args],
            capture_output=True, text=True, timeout=30,
        )

    def test_matches_glyph_shapes_despite_scrambled_pdf_text(self):
        import fitz

        with fitz.open(self.pdf) as document:
            self.assertIn("XYZ ZYX", document[0].get_text())
            self.assertIn("XYZZ", document[0].get_text())

        result = self.run_reader("--pages", "1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), ["[Page 1]", "TEL LET", "TELL"])
        self.assertIn("font matching", result.stderr)

    def test_reference_directory_accepts_same_letter_in_two_styles(self):
        templates = self.root / "fonts"
        templates.mkdir()
        for name in ("cipher-template.ttf", "cipher-template-italic.ttf"):
            shutil.copyfile(self.reference, templates / name)
        result = self.run_reader("--pages", "3", "--reference-font", str(templates), reference=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("font matching", result.stderr)
        self.assertEqual(result.stdout.splitlines(), ["[Page 3]", "TELL"])

    def test_reads_painted_positions_and_skips_invisible_glyphs(self):
        result = self.run_reader("--pages", "3")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("font matching", result.stderr)
        self.assertEqual(result.stdout.splitlines(), ["[Page 3]", "TELL"])

    @unittest.skipUnless(shutil.which("pdftoppm"), "pdftoppm is unavailable")
    def test_find_crop_contains_visible_match_at_expected_position(self):
        from PIL import Image, ImageChops

        crops = self.root / "crops"
        renders = self.root / "renders"
        result = self.run_reader(
            "--pages", "1", "--find", "TELL", "--context", "0", "--dpi", "72",
            "--crop-dir", str(crops), "--render-dir", str(renders),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("TELL", result.stdout)
        self.assertIn("font matching", result.stderr)
        self.assertEqual([path.name for path in crops.glob("*.png")], ["page-1-match-1.png"])
        with Image.open(crops / "page-1-match-1.png") as crop, Image.open(
            renders / "page-1.png"
        ) as page:
            crop_ink = ImageChops.invert(crop.convert("L"))
            expected_ink = ImageChops.invert(page.crop((0, 100, page.width, page.height)).convert("L"))
            self.assertEqual(crop_ink.crop(crop_ink.getbbox()).tobytes(),
                             expected_ink.crop(expected_ink.getbbox()).tobytes())

    @unittest.skipUnless(
        shutil.which("pdftoppm") and shutil.which("tesseract"), "OCR dependencies are unavailable"
    )
    def test_falls_back_to_ocr_when_pdf_clips_hidden_text(self):
        languages = subprocess.run(
            ["tesseract", "--list-langs"], capture_output=True, text=True, check=True, timeout=30,
        )
        if "eng" not in languages.stdout.splitlines():
            self.skipTest("The Tesseract English model is unavailable")
        result = self.run_reader("--pages", "2")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("OCR fallback", result.stderr)
        self.assertEqual(result.stdout.splitlines(), ["[Page 2]", "TEL LET"])

    def test_reports_invalid_reference_without_a_traceback(self):
        self.reference.write_bytes(b"Invalid TrueType data")
        result = self.run_reader("--pages", "1")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("read_document:", result.stderr)
        self.assertIn("reference", result.stderr.lower())
        self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
