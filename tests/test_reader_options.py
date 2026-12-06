"""Integration coverage for reader option combinations."""

from contextlib import redirect_stderr, redirect_stdout
from importlib.util import find_spec
import io
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from test_find import READER
from test_visible_page import run_reader, write_cropped_pdf


class LazyRenderTests(unittest.TestCase):
    def test_renders_only_accepted_hits_and_only_once_per_page(self):
        sys.path.insert(0, str(READER.parent))
        self.addCleanup(sys.path.remove, str(READER.parent))
        import find_passage
        import read_document

        header = "level\tblock_num\tpar_num\tline_num\tleft\ttop\twidth\theight\tconf\ttext\n"
        rows = "5\t1\t1\t1\t20\t20\t50\t20\t-1\tAlpha\n"
        rows += "5\t1\t1\t2\t20\t80\t50\t20\t-1\tAlpha\n"
        reader = Mock()
        reader.page_tsv.side_effect = [header + rows.replace("Alpha", "Beta"), header + rows]
        rendered = Path("rendered.png")
        with tempfile.TemporaryDirectory() as workdir, redirect_stdout(io.StringIO()), \
                redirect_stderr(io.StringIO()), \
                patch.dict(sys.modules, {"font_reader": SimpleNamespace(FontReader=Mock(return_value=reader))}), \
                patch.object(read_document, "run_tool", return_value="Pages: 2\n"), \
                patch.object(read_document, "render_page", return_value=rendered) as render, \
                patch.object(find_passage, "crop_image", side_effect=lambda image, words, destination: destination) as crop:
            root = Path(workdir)
            pdf = root / "input.pdf"
            pdf.write_bytes(b"%PDF-1.4\n")
            read_document.read_document(pdf, None, "eng", find="Alpha", literal=True,
                                        context=0, crop_dir=root / "evidence", dpi=150,
                                        reference_font=root / "template.ttf")

        render.assert_called_once()
        self.assertEqual(render.call_args.args[:3], (pdf, 2, 150))
        self.assertEqual([call.args[0] for call in crop.call_args_list], [rendered, rendered])
        self.assertEqual([call.args[2].name for call in crop.call_args_list],
                         ["page-2-match-1.png", "page-2-match-2.png"])

    def test_batch_reads_each_page_once_and_shares_an_evidence_render(self):
        sys.path.insert(0, str(READER.parent))
        self.addCleanup(sys.path.remove, str(READER.parent))
        import find_passage
        import read_document

        header = "level\tblock_num\tpar_num\tline_num\tleft\ttop\twidth\theight\tconf\ttext\n"
        row = "5\t1\t1\t1\t20\t20\t50\t20\t-1\t"
        reader = Mock()
        reader.page_tsv.side_effect = [header + row + "Zeta\n",
                                       header + row + "Alpha Beta\n"]
        rendered = Path("rendered.png")
        with tempfile.TemporaryDirectory() as workdir, redirect_stdout(io.StringIO()), \
                redirect_stderr(io.StringIO()), \
                patch.dict(sys.modules, {"font_reader": SimpleNamespace(FontReader=Mock(return_value=reader))}), \
                patch.object(read_document, "run_tool", return_value="Pages: 3\n"), \
                patch.object(read_document, "render_page", return_value=rendered) as render, \
                patch.object(find_passage, "crop_image", side_effect=lambda image, words, destination: destination) as crop:
            root = Path(workdir)
            pdf = root / "input.pdf"
            pdf.write_bytes(b"%PDF-1.4\n")
            read_document.read_document(pdf, None, "eng", find=["Alpha", "Beta"],
                                        context=0, max_matches=1, crop_dir=root / "evidence",
                                        reference_font=root / "template.ttf")

        self.assertEqual([call.args for call in reader.page_tsv.call_args_list], [(1, 300), (2, 300)])
        render.assert_called_once()
        self.assertEqual([call.args[0] for call in crop.call_args_list], [rendered, rendered])
        self.assertEqual([call.args[2].name for call in crop.call_args_list],
                         ["query-1-page-2-match-1.png", "query-2-page-2-match-1.png"])


@unittest.skipUnless(find_spec("PIL"), "Pillow is unavailable")
@unittest.skipUnless(
    all(shutil.which(tool) for tool in ("pdfinfo", "pdftocairo", "tesseract")),
    "Poppler or Tesseract is unavailable",
)
class RegionReaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        languages = subprocess.run(
            ["tesseract", "--list-langs"], capture_output=True, text=True, check=True, timeout=30
        )
        if "eng" not in languages.stdout.splitlines():
            raise unittest.SkipTest("The Tesseract English model is unavailable")

    def test_selects_one_column_and_retains_the_same_full_cairo_raster(self):
        from PIL import Image, ImageDraw, ImageFont

        with tempfile.TemporaryDirectory() as workdir:
            root = Path(workdir)
            pdf = root / "columns.pdf"
            renders = root / "renders"
            image = Image.new("RGB", (1100, 500), "white")
            draw = ImageDraw.Draw(image)
            font = ImageFont.load_default(size=40)
            draw.text((40, 100), "Tala signed the release.", fill="black", font=font)
            draw.text((40, 160), "Certificate: RED-994.", fill="black", font=font)
            draw.text((580, 100), "Nadia signed the release.", fill="black", font=font)
            draw.text((580, 160), "Certificate: BLUE-338.", fill="black", font=font)
            image.save(pdf, resolution=150)

            result = run_reader(pdf, "--region", "50,0,100,100", "--dpi", "150",
                                "--render-dir", str(renders), "--find", "BLUE-338", "--literal")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("[Page 1, match 1]", result.stdout)
            self.assertIn("Nadia signed the release.", result.stdout)
            self.assertIn("BLUE-338.", result.stdout)
            self.assertNotIn("Tala", result.stdout)
            self.assertNotIn("RED-994", result.stdout)

            cairo = root / "expected"
            subprocess.run(
                ["pdftocairo", "-f", "1", "-l", "1", "-r", "150", "-cropbox", "-gray",
                 "-png", "-singlefile", str(pdf), str(cairo)],
                check=True, capture_output=True, timeout=30,
            )
            self.assertEqual((renders / "page-1.png").read_bytes(),
                             cairo.with_suffix(".png").read_bytes())

    def test_region_search_with_font_reference_retains_full_display_page(self):
        from PIL import Image, ImageChops

        with tempfile.TemporaryDirectory() as workdir:
            root = Path(workdir)
            pdf, renders, evidence = root / "document.pdf", root / "renders", root / "evidence"
            write_cropped_pdf(pdf)
            result = run_reader(pdf, "--reference-font", str(root / "reference.ttf"),
                                "--region", "0,20,95,40", "--find", "Visible invoice",
                                "--literal", "--crop-dir", str(evidence), "--render-dir",
                                str(renders), "--dpi", "72")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("[Page 1] OCR fallback for selected region", result.stderr)
            self.assertIn("[Page 1, match 1]", result.stdout)
            self.assertIn("Visible invoice", result.stdout)
            with Image.open(renders / "page-1.png") as page:
                self.assertEqual(page.size, (240, 360))
            with Image.open(evidence / "page-1-match-1.png") as crop:
                self.assertIsNotNone(ImageChops.invert(crop.convert("L")).getbbox())
