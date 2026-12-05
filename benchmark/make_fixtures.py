"""Generate two original PDFs that look alike and extract differently."""

import argparse
from pathlib import Path
import random

import pymupdf
from fontTools.ttLib import TTFont


HERE = Path(__file__).resolve().parent
FONT = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")


def add_object(document, body, stream=None):
    ref = document.get_new_xref()
    document.update_object(ref, body)
    if stream is not None:
        document.update_stream(ref, stream)
    return ref


def lines_at_positions(lines):
    for index, line in enumerate(lines):
        if line:
            yield line, 225 if line in {"MÁRA", "ELI"} else 72, 86 + index * 22


def make_source(pages, font_path, output):
    with pymupdf.open() as document:
        for lines in pages:
            page = document.new_page(width=612, height=792)
            for line, x, y in lines_at_positions(lines):
                page.insert_text((x, y), line, fontsize=14,
                                 fontname="SourceSans", fontfile=str(font_path))
        document.save(output, deflate=True, no_new_id=True)


def make_pdf(pages, font_path, seed, output):
    with TTFont(font_path) as font:
        if "glyf" not in font:
            raise ValueError("A TrueType font with glyf outlines is required")
        cmap = font.getBestCmap()
        units = font["head"].unitsPerEm
        metrics = font["hmtx"].metrics
        bounds = font["head"]
        def scale(value):
            return round(value * 1000 / units)

        bbox = " ".join(
            str(scale(value))
            for value in (bounds.xMin, bounds.yMin, bounds.xMax, bounds.yMax)
        )
        ascent = scale(font["hhea"].ascent)
        descent = scale(font["hhea"].descent)
        glyphs = {
            char: (font.getGlyphID(cmap[ord(char)]), scale(metrics[cmap[ord(char)]][0]))
            for char in {char for page in pages for line in page for char in line}
        }
    # Assign different printable ASCII CIDs to every visible character.
    # The intentionally wrong ToUnicode map tells extractors those CIDs
    # are ordinary ASCII, while the CIDToGIDMap selects the correct glyph.
    generator = random.Random(seed)
    chars = sorted(glyphs.keys() - {" "})
    codes = generator.sample(range(33, 127), len(chars))
    encoding = {" ": 32, **dict(zip(chars, codes))}
    cid_to_gid = bytearray(2 * (max(encoding.values()) + 1))
    widths = []
    mappings = []
    for char, cid in sorted(encoding.items(), key=lambda item: item[1]):
        gid, width = glyphs[char]
        cid_to_gid[2 * cid : 2 * cid + 2] = gid.to_bytes(2, "big")
        widths.append(f"{cid} [{width}]")
        mappings.append(f"<{cid:04X}> <{cid:04X}>")

    with pymupdf.open() as document:
        font_data = font_path.read_bytes()
        embedding = add_object(document, f"<< /Length1 {len(font_data)} >>", font_data)
        descriptor = add_object(
            document,
            f"<< /Type /FontDescriptor /FontName /FixtureSans /Flags 32 "
            f"/FontBBox [{bbox}] /ItalicAngle 0 /Ascent {ascent} /Descent {descent} "
            f"/CapHeight 750 /StemV 80 /FontFile2 {embedding} 0 R >>",
        )
        cid_map = add_object(document, "<< >>", bytes(cid_to_gid))
        descendant = add_object(
            document,
            f"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /FixtureSans "
            f"/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> "
            f"/FontDescriptor {descriptor} 0 R /CIDToGIDMap {cid_map} 0 R "
            f"/W [{' '.join(widths)}] >>",
        )
        unicode_program = "\n".join(
            [
                "/CIDInit /ProcSet findresource begin",
                "12 dict begin",
                "begincmap",
                "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def",
                "/CMapName /FixtureUnicode def",
                "/CMapType 2 def",
                "1 begincodespacerange",
                "<0000> <FFFF>",
                "endcodespacerange",
                f"{len(mappings)} beginbfchar",
                *mappings,
                "endbfchar",
                "endcmap",
                "CMapName currentdict /CMap defineresource pop",
                "end",
                "end",
            ]
        ).encode("ascii")
        unicode_ref = add_object(document, "<< >>", unicode_program)
        type0 = add_object(
            document,
            f"<< /Type /Font /Subtype /Type0 /BaseFont /FixtureSans "
            f"/Encoding /Identity-H /DescendantFonts [{descendant} 0 R] "
            f"/ToUnicode {unicode_ref} 0 R >>",
        )
        resources = add_object(document, f"<< /Font << /F1 {type0} 0 R >> >>")
        for lines in pages:
            page = document.new_page(width=612, height=792)
            drawing = ["BT", "/F1 14 Tf", "0 g"]
            for line, x, y in lines_at_positions(lines):
                encoded = "".join(f"{encoding[char]:04X}" for char in line)
                drawing.extend([f"1 0 0 1 {x} {792 - y} Tm", f"<{encoded}> Tj"])
            drawing.append("ET")
            contents = add_object(document, "<< >>", "\n".join(drawing).encode("ascii"))
            document.xref_set_key(page.xref, "Resources", f"{resources} 0 R")
            document.xref_set_key(page.xref, "Contents", f"{contents} 0 R")
        document.save(output, deflate=True, no_new_id=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--font", type=Path, default=FONT)
    parser.add_argument("--output", type=Path, default=HERE / "generated")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    lines = (HERE / "scene.txt").read_text(encoding="utf-8").splitlines()
    pages = [["REHEARSAL COPY", "The scene starts on page two."], lines]
    make_source(pages, args.font, args.output / "source.pdf")
    for seed, label in [(187, "a"), (429, "b")]:
        make_pdf(pages, args.font, seed, args.output / f"synthetic-{label}.pdf")


if __name__ == "__main__":
    main()
