"""Regression tests for the document reader's lookup and transcription modes."""

from contextlib import redirect_stdout
from importlib.util import find_spec
import io
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest


READER = Path(__file__).resolve().parents[1] / "scripts" / "read_document.py"


def write_pdf(path, page_lines):
    """Write a small two-page PDF using only the standard library."""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [4 0 R 6 0 R] /Count 2 >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier-Bold >>",
    ]
    for page_number, lines in enumerate(page_lines):
        content_id = 5 + page_number * 2
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> "
            f"/Contents {content_id} 0 R >>".encode("ascii")
        )
        lines = "\n".join(f"({line}) Tj T*" for line in lines)
        stream = f"BT /F1 20 Tf 31 TL 72 720 Td\n{lines}\nET\n".encode("ascii")
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"endstream")

    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, obj in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf.extend(f"{index} 0 obj\n".encode("ascii") + obj + b"\nendobj\n")
    xref_offset = len(pdf)
    pdf.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for offset in offsets:
        pdf.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    pdf.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_offset}\n%%EOF\n".encode("ascii")
    )
    path.write_bytes(pdf)


class PassageMatchingTests(unittest.TestCase):
    def test_accent_folded_phrase_spanning_lines_keeps_literal_ocr(self):
        helper = runpy.run_path(str(READER.with_name("find_passage.py")))
        tsv = (
            "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\t"
            "left\ttop\twidth\theight\tconf\ttext\n"
            "5\t1\t1\t1\t1\t1\t10\t10\t40\t10\t95\tMÁRA,\n"
            "5\t1\t1\t1\t2\t1\t10\t30\t40\t10\t95\t2024\n"
            "5\t1\t1\t2\t1\t1\t10\t50\t40\t10\t95\tNEXT\n"
        )
        report_matches = helper["report_matches"]
        tokens = helper["tokens"]
        with redirect_stdout(io.StringIO()) as output:
            found = report_matches(tsv, tokens("mara 2024"), 0, 5, None, 2, None)
            wrong_number = report_matches(tsv, tokens("mara 2025"), 0, 5, None, 2, None)
            wrong_paragraph = report_matches(tsv, tokens("2024 next"), 0, 5, None, 2, None)
        self.assertEqual((found, wrong_number, wrong_paragraph), (1, 0, 0))
        self.assertEqual(output.getvalue(), "[Page 2, match 1]\nMÁRA,\n2024\n")


class ReaderLookupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for command in ("pdfinfo", "pdftoppm", "tesseract"):
            if not shutil.which(command):
                raise unittest.SkipTest(f"{command} is unavailable")
        languages = subprocess.run(
            ["tesseract", "--list-langs"], capture_output=True, text=True, check=True
        )
        if "eng" not in languages.stdout.splitlines():
            raise unittest.SkipTest("The Tesseract English model is unavailable")

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reader find ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.pdf = self.root / "sample document.pdf"
        write_pdf(self.pdf, [
            ["Confidential cover"],
            [
                "Distant header",
                "The delivery took place on a Friday.",
                "Invoice 2024 covered the shipment.",
                "The package arrived at dawn.",
                "Distant footer",
            ],
        ])

    def run_reader(self, *args):
        return subprocess.run(
            [sys.executable, str(READER), self.pdf.name, *args],
            cwd=self.root,
            env={**os.environ, "LC_ALL": "C"},
            capture_output=True,
            text=True,
            timeout=30,
        )

    @unittest.skipUnless(find_spec("PIL"), "Pillow is unavailable")
    def test_find_returns_evidence_and_only_adjacent_lines(self):
        options = (
            "--pages", "2",
            "--find", "invoice 2024",
            "--cache-dir", "private cache",
            "--crop-dir", "evidence crops",
        )
        result = self.run_reader(*options)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout.lower(), r"\[page 2, match 1\]")
        self.assertIn("Invoice 2024", result.stdout)
        self.assertIn("The delivery took place on a Friday.", result.stdout)
        self.assertIn("The package arrived at dawn.", result.stdout)
        self.assertNotIn("Distant header", result.stdout)
        self.assertNotIn("Distant footer", result.stdout)
        self.assertNotIn("Confidential cover", result.stdout)
        self.assertNotIn("private cache", result.stdout)
        self.assertTrue(any((self.root / "private cache").iterdir()))
        crops = list((self.root / "evidence crops").glob("*.png"))
        self.assertEqual(len(crops), 1)
        self.assertTrue(crops[0].read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))

    def test_find_does_not_substitute_other_numbers(self):
        result = self.run_reader("--find", "invoice 2025")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("no match", result.stdout.lower())
        self.assertNotIn("Invoice 2024", result.stdout)

    def test_multiple_find_options_report_independent_results_in_query_order(self):
        result = self.run_reader(
            "--find", "Invoice 2024", "--find", "Confidential cover", "--find", "missing",
            "--max-matches", "1", "--context", "0",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        first, second, third = result.stdout.split("[Query ")[1:]
        self.assertTrue(first.startswith('1] "Invoice 2024"\n[Page 2, match 1]\n'))
        self.assertTrue(second.startswith('2] "Confidential cover"\n[Page 1, match 1]\n'))
        self.assertTrue(third.startswith('3] "missing"\nNo matching words'))
        self.assertIn("Stopped at the match limit (1).", first)
        self.assertIn("Stopped at the match limit (1).", second)

    def test_find_limits_results_and_reuses_cached_ocr(self):
        opts = ("--pages", "2", "--cache-dir", "private cache", "--context", "0")
        capped = self.run_reader(*opts, "--find", "the", "--max-matches", "1")
        self.assertEqual(capped.returncode, 0, capped.stderr)
        self.assertEqual(capped.stdout.count("[Page 2, match "), 1, capped.stdout)
        self.assertIn("The delivery took place on a Friday.", capped.stdout)
        self.assertNotIn("The package arrived at dawn.", capped.stdout)

        cache = self.root / "private cache"
        initial = {entry: entry.stat().st_mtime_ns for entry in cache.rglob("*") if entry.is_file()}
        self.assertTrue(initial)
        warm = self.run_reader(*opts, "--find", "package arrived")
        self.assertEqual(warm.returncode, 0, warm.stderr)
        self.assertIn("The package arrived at dawn.", warm.stdout)
        self.assertNotIn("The delivery took place on a Friday.", warm.stdout)
        self.assertNotIn("private cache", warm.stdout)
        self.assertEqual(
            {entry: entry.stat().st_mtime_ns for entry in cache.rglob("*") if entry.is_file()},
            initial,
        )

    def test_default_transcription_remains_paged_plain_text(self):
        result = self.run_reader("--pages", "2")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("[Page 2]\n"), result.stdout)
        self.assertIn("Distant header", result.stdout)
        self.assertIn("Invoice 2024 covered the shipment.", result.stdout)
        self.assertIn("Distant footer", result.stdout)
        self.assertNotIn("Confidential cover", result.stdout)
        self.assertEqual(list(self.root.iterdir()), [self.pdf])


if __name__ == "__main__":
    unittest.main()
