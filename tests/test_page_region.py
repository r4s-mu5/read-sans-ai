"""Exercise region percentages and their coordinates in OCR and evidence."""

from importlib.util import find_spec
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from test_find import READER
from test_visible_page import orientation_exif, run_reader, write_cropped_pdf

sys.path.insert(0, str(READER.parent))
from page_region import crop_region, parse_region


class RegionParsingTests(unittest.TestCase):
    def test_fractional_edges_and_full_page(self):
        self.assertEqual(parse_region("0, 12.5, 65.25, 100"), (0, 12.5, 65.25, 100))
        self.assertEqual(parse_region("0,0,100,100"), (0, 0, 100, 100))

    def test_invalid_edges(self):
        for value in ("", "1,2,3", "two,1,50,100", "nan,1,50,100", "1,2,50,inf",
                      "-1,2,3,4", "1,2,3,101", "10,20,10,40", "10,20,30,19"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "--region"):
                parse_region(value)


@unittest.skipUnless(find_spec("PIL"), "Pillow is unavailable")
class RegionPixelTests(unittest.TestCase):
    def test_fractional_edges_round_outward_and_keep_dpi(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as workdir:
            source = Path(workdir) / "source.png"
            output = source.with_name("region.png")
            image = Image.new("L", (100, 50), 255)
            image.putpixel((10, 5), 0)
            image.putpixel((30, 15), 100)
            image.save(source, dpi=(300, 150))

            crop_region(source, output, parse_region("10.1,10.1,30.1,30.1"))
            with Image.open(output) as crop:
                self.assertEqual(crop.size, (21, 11))
                self.assertEqual(crop.getpixel((0, 0)), 0)
                self.assertEqual(crop.getpixel((20, 10)), 100)
                self.assertEqual(tuple(round(axis) for axis in crop.info["dpi"]), (300, 150))

    def test_subpixel_region_still_contains_one_pixel(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as workdir:
            source = Path(workdir) / "source.png"
            output = source.with_name("region.png")
            Image.new("L", (100, 50), 255).save(source)

            for value in ("0,0,1e-999999999,100",
                          "99.99999999999999999999999999999999,0,100,100"):
                with self.subTest(value=value):
                    crop_region(source, output, parse_region(value))
                    with Image.open(output) as crop:
                        self.assertEqual(crop.size, (1, 50))


@unittest.skipUnless(find_spec("PIL") and shutil.which("tesseract"),
                     "Pillow or Tesseract is unavailable")
class RegionOCRTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        languages = subprocess.run(["tesseract", "--list-langs"], capture_output=True,
                                   check=True, text=True)
        if "eng" not in languages.stdout.splitlines():
            raise unittest.SkipTest("The Tesseract English model is unavailable")

    def setUp(self):
        workdir = tempfile.TemporaryDirectory()
        self.addCleanup(workdir.cleanup)
        self.root = Path(workdir.name)

    def test_region_uses_displayed_jpeg_orientation(self):
        from PIL import Image, ImageDraw, ImageFont

        jpeg = self.root / "turned.jpg"
        upright = Image.new("L", (800, 360), 255)
        draw = ImageDraw.Draw(upright)
        font = ImageFont.load_default(size=48)
        draw.text((110, 50), "Northern invoice", fill=0, font=font)
        draw.text((110, 240), "Southern invoice", fill=0, font=font)
        upright.transpose(Image.Transpose.ROTATE_90).save(
            jpeg, exif=orientation_exif(6, "<"), quality=95, dpi=(150, 150)
        )

        result = run_reader(jpeg, "--region", "0,0,100,50")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("[Page 1]", result.stdout)
        self.assertIn("Northern invoice", result.stdout)
        self.assertNotIn("Southern", result.stdout)

    @unittest.skipUnless(shutil.which("pdftocairo") and shutil.which("pdfinfo"),
                         "Poppler is unavailable")
    def test_region_uses_rotated_pdf_crop_box_and_retains_full_page(self):
        from PIL import Image

        pdf = self.root / "cropped.pdf"
        write_cropped_pdf(pdf)
        renders = self.root / "renders"
        evidence = self.root / "evidence"
        result = run_reader(pdf, "--region", "0,20,100,45", "--dpi", "72",
                            "--render-dir", str(renders), "--find", "invoice",
                            "--crop-dir", str(evidence))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("[Page 1, match 1]", result.stdout)
        self.assertIn("Visible invoice", result.stdout)
        self.assertNotIn("Hidden", result.stdout)
        with Image.open(renders / "page-1.png") as page:
            self.assertEqual(page.size, (240, 360))
        with Image.open(evidence / "page-1-match-1.png") as crop:
            self.assertLessEqual(crop.height, 90)
            self.assertEqual(crop.convert("L").getextrema()[0], 0)
