"""Verify literal OCR matching and the source of reported evidence."""

from contextlib import redirect_stdout
import io
from pathlib import Path
import runpy
import unittest


HELPER = Path(__file__).resolve().parents[1] / "scripts" / "find_passage.py"
REPORT_MATCHES = runpy.run_path(str(HELPER))["report_matches"]


def tsv(*lines):
    rows = ["level\tblock_num\tpar_num\tline_num\tleft\ttop\twidth\theight\tconf\ttext"]
    for line, (paragraph, words) in enumerate(lines, start=1):
        for column, (word, confidence) in enumerate(words):
            rows.append(f"5\t1\t{paragraph}\t{line}\t{column * 60}\t{line * 20}\t50\t10\t{confidence}\t{word}")
    return "\n".join(rows)


class LiteralLookupTests(unittest.TestCase):
    def lookup(self, data, query):
        with redirect_stdout(io.StringIO()) as output:
            found = REPORT_MATCHES(data, query, 0, 5, None, 2, None, literal=True)
        return found, output.getvalue()

    def test_exact_case_punctuation_and_accents(self):
        data = tsv((1, [("MÁRA-2024,", 95)]))
        self.assertEqual(self.lookup(data, "MÁRA-2024,")[0], 1)
        self.assertEqual(self.lookup(data, ",")[0], 1)
        for query in ("mára-2024,", "MARA-2024,", "MÁRA 2024,", "MÁRA-2024."):
            with self.subTest(query=query):
                self.assertEqual(self.lookup(data, query), (0, ""))

    def test_blocks_partial_identifiers(self):
        data = tsv(
            (1, [("XAB-2024", 95), ("AB-20240", 95), ("prefix_AB-2024", 95)]),
            (1, [("(AB-2024)", 95)]),
        )
        self.assertEqual(self.lookup(data, "AB-2024"), (1, "[Page 2, match 1]\n(AB-2024)\n"))
        self.assertEqual(self.lookup(tsv((1, [("CAFE\u0301", 95)])), "CAFE"), (0, ""))

    def test_blocks_connected_identifiers_and_allows_surrounding_punctuation(self):
        data = tsv(
            (1, [("AB-100-X", 95), ("AB-100‑X", 95), ("AB-100.X", 95), ("AB-100’X", 95)]),
            (1, [("XX/VA/391", 95)]),
            (1, [("AB-100.", 95), ("'VA/391'", 95)]),
        )
        expected = (1, "[Page 2, match 1]\nAB-100. 'VA/391'\n")
        self.assertEqual(self.lookup(data, "AB-100"), expected)
        self.assertEqual(self.lookup(data, "AB-100."), expected)
        self.assertEqual(self.lookup(data, "VA/391"), expected)

    def test_preserves_line_boundaries_and_hit_confidence_in_evidence(self):
        data = tsv(
            (1, [("Reference:", 95)]),
            (1, [("AB-2024", 60)]),
            (2, [("Next", 95)]),
        )
        found, output = self.lookup(data, "Reference: \n AB-2024")
        self.assertEqual(found, 1)
        self.assertEqual(
            output,
            "[Page 2, match 1]\nReference:\nAB-2024\n"
            "Low OCR confidence in the match. Verify the visible characters.\n",
        )
        self.assertEqual(self.lookup(data, "AB-2024 Next"), (0, ""))


if __name__ == "__main__":
    unittest.main()
