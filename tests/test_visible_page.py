"""Integration tests for the pixel coordinate space used by the reader."""

from importlib.util import find_spec
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

from test_find import READER


def write_cropped_pdf(path):
    stream = (
        b"BT /F1 22 Tf 0 1 -1 0 230 160 Tm (Visible invoice) Tj ET\n"
        b"BT /F1 22 Tf 0 1 -1 0 520 160 Tm (Hidden invoice) Tj ET\n"
    )
    objects = (
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 /CropBox [120 140 480 380] >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600] "
        b"/Rotate 90 /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier-Bold >>",
        f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"endstream",
    )
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, obj in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf.extend(f"{index} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(pdf)
    pdf.extend(b"xref\n0 6\n0000000000 65535 f \n")
    for offset in offsets:
        pdf.extend(f"{offset:010d} 00000 n \n".encode())
    pdf.extend(f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    path.write_bytes(pdf)


def run_reader(path, *args, no_site=False):
    return subprocess.run(
        [sys.executable, *(("-E", "-S") if no_site else ()), str(READER), str(path), *args],
        capture_output=True, text=True, timeout=30,
    )


def orientation_exif(orientation, endian):
    prefix = b"II" if endian == "<" else b"MM"
    header = struct.pack(endian + "HI", 42, 8)
    directory = struct.pack(endian + "HHHIHHI", 1, 274, 3, 1, orientation, 0, 0)
    return b"Exif\0\0" + prefix + header + directory


@unittest.skipUnless(find_spec("PIL"), "Pillow is unavailable")
class VisiblePageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("tesseract"):
            raise unittest.SkipTest("Tesseract is unavailable")
        languages = subprocess.run(
            ["tesseract", "--list-langs"], capture_output=True, text=True, check=True
        )
        if "eng" not in languages.stdout.splitlines():
            raise unittest.SkipTest("The Tesseract English model is unavailable")

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reader visible ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    @unittest.skipUnless(
        shutil.which("pdfinfo") and shutil.which("pdftoppm"), "Poppler is unavailable"
    )
    def test_pdf_renders_inherited_crop_box_in_rotated_page_coordinates(self):
        from PIL import Image

        pdf = self.root / "cropped.pdf"
        write_cropped_pdf(pdf)
        renders = self.root / "renders"
        evidence = self.root / "evidence"
        result = run_reader(pdf, "--render-dir", str(renders), "--dpi", "72")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Visible invoice", result.stdout)
        self.assertNotIn("Hidden", result.stdout)
        with Image.open(renders / "page-1.png") as rendered:
            self.assertEqual(rendered.size, (240, 360))
        result = run_reader(pdf, "--find", "invoice", "--crop-dir", str(evidence), "--dpi", "72")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Visible invoice", result.stdout)
        self.assertNotIn("Hidden", result.stdout)
        first_crop = evidence / "page-1-match-1.png"
        self.assertEqual(list(evidence.glob("*.png")), [first_crop])
        first_bytes = first_crop.read_bytes()
        result = run_reader(pdf, "--find", "visible", "--crop-dir", str(evidence), "--dpi", "72")
        self.assertEqual(result.returncode, 0, result.stderr)
        next_crop = evidence / "page-1-match-1-2.png"
        self.assertIn(f"Crop: {next_crop}", result.stdout)
        self.assertEqual(set(evidence.glob("*.png")), {first_crop, next_crop})
        self.assertEqual(first_crop.read_bytes(), first_bytes)
        with Image.open(next_crop) as crop:
            self.assertLess(crop.convert("L").getextrema()[0], 128)

    def test_jpeg_reads_and_crops_all_exif_orientations(self):
        from PIL import Image, ImageDraw, ImageFont

        upright = Image.new("L", (800, 250), 255)
        draw = ImageDraw.Draw(upright)
        font = ImageFont.load_default(size=48)
        draw.text((110, 82), "Visible invoice 2042", fill=0, font=font)
        transforms = {
            2: Image.Transpose.FLIP_LEFT_RIGHT,
            3: Image.Transpose.ROTATE_180,
            4: Image.Transpose.FLIP_TOP_BOTTOM,
            5: Image.Transpose.TRANSPOSE,
            6: Image.Transpose.ROTATE_90,
            7: Image.Transpose.TRANSVERSE,
            8: Image.Transpose.ROTATE_270,
        }
        for orientation, inverse in transforms.items():
            with self.subTest(orientation=orientation):
                jpeg = self.root / f"oriented-{orientation}.jpg"
                stored = upright.transpose(inverse)
                exif = orientation_exif(orientation, "<" if orientation % 2 == 0 else ">")
                stored.save(jpeg, exif=exif, quality=95, dpi=(150, 150))
                evidence = self.root / f"evidence-{orientation}"
                result = run_reader(jpeg, "--find", "visible invoice 2042",
                                    "--crop-dir", str(evidence))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("Visible invoice 2042", result.stdout)
                crops = list(evidence.glob("*.png"))
                self.assertEqual(len(crops), 1)
                result = subprocess.run(
                    ["tesseract", str(crops[0]), "stdout", "--psm", "7"],
                    check=True, capture_output=True, text=True, timeout=30,
                )
                self.assertIn("Visible invoice 2042", result.stdout)

        ordinary = self.root / "ordinary.jpg"
        upright.save(ordinary, exif=orientation_exif(1, ">"), quality=95)
        result = run_reader(ordinary, no_site=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Visible invoice 2042", result.stdout)
        result = run_reader(jpeg, no_site=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Install Pillow to read JPEGs with EXIF rotation or reflection", result.stderr)
