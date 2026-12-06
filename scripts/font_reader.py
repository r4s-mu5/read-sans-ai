"""Offline glyph matching for simple black text pages, with rendered-page verification."""

from collections import defaultdict
from io import BytesIO
import math
from pathlib import Path
import unicodedata

import fitz
import numpy as np
from fontTools.fontBuilder import FontBuilder
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFont

TSV_HEADER = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"


def tile(font, char):
    image = Image.new("L", (128, 128))
    ImageDraw.Draw(image).text((64, 87), char, anchor="ms", font=font, fill=255)
    return np.asarray(image).astype(np.float32) / 255


def load_reference(path):
    path = Path(path)
    if path.is_dir():
        names = ("cipher-template.ttf", "cipher-template-italic.ttf", "cipher-template-sans.ttf")
        paths = [path / name for name in names if (path / name).is_file()]
        if not paths:
            raise ValueError("No Sans AI template TTFs found in the reference directory.")
    else:
        paths = [path]
    labels, tiles = [], []
    for template in paths:
        with TTFont(template) as font:
            cmap = font.getBestCmap() or {}
            chars = [chr(c) for c in cmap if chr(c).isprintable()
                     and (c == 32 or not chr(c).isspace())]
            if not 2 <= len(chars) <= 512:
                raise ValueError("Reference must contain 2–512 printable glyphs")
            face = ImageFont.truetype(str(template), 82)
            labels.extend(chars)
            tiles.extend(tile(face, ch) for ch in chars)
    templates = np.stack(tiles).reshape(len(tiles), -1)
    squared_norms = np.einsum("ij,ij->i", templates, templates)
    return np.array(labels), templates, squared_norms


class MatchingFont:
    def __init__(self, data, reference):
        font = TTFont(BytesIO(data))
        names = font.getGlyphOrder()
        if len(names) > 6400 or "glyf" not in font:
            raise ValueError("Unsupported font")
        builder = FontBuilder(font=font)
        builder.setupCharacterMap({0xE000 + i: name for i, name in enumerate(names)})
        if "name" not in font:
            builder.setupNameTable({"familyName": "VisualSubset", "styleName": "Regular"})
        if "OS/2" not in font:
            builder.setupOS2()
        if "post" not in font:
            builder.setupPost()
        buffer = BytesIO()
        font.save(buffer)
        self.data = buffer.getvalue()
        self.count = len(names)
        self.face = ImageFont.truetype(BytesIO(self.data), 82)
        self.reference = reference
        self.matches = {}

    def identify(self, gid):
        if gid not in self.matches:
            if gid <= 0 or gid >= self.count:
                return None
            target = tile(self.face, chr(0xE000 + gid)).ravel()
            chars, templates, squared_norms = self.reference
            target_norm = np.dot(target, target)
            # Expand the squared distance to avoid a full array of per-pixel differences.
            costs = squared_norms + target_norm - 2 * np.einsum("ij,j->i", templates, target)
            first = costs.argmin()
            # Styles may share an identical letterform. Only a different
            # character can be a competing interpretation of the glyph.
            runner_up = costs[chars != chars[first]].min()
            # Normalize by ink so punctuation receives the same scrutiny as letters.
            energy = max(1, target_norm)
            best = costs[first] / energy
            margin = (runner_up - costs[first]) / energy
            self.matches[gid] = chars[first] if best < .35 and margin > .025 else None
        return self.matches[gid]


class FontReader:
    def __init__(self, pdf_path, reference_path):
        try:
            self.reference = load_reference(reference_path)
        except Exception as error:
            raise ValueError(f"Cannot use the reference font: {error}") from error
        self.doc = fitz.open(pdf_path)
        self.fonts = {}
        self.postscript_names = {}
        self.courier = fitz.Font("cour")
        self.courier_map = {self.courier.has_glyph(c): chr(c) for c in range(32, 256)
                            if chr(c).isprintable() and self.courier.has_glyph(c)}

    def close(self):
        self.doc.close()

    def page_tsv(self, one_based_page, dpi):
        try:
            return self._page_tsv(one_based_page, dpi)
        except Exception:
            # Unsupported or malformed page/font. The caller has an OCR fallback.
            return None

    def _page_tsv(self, one_based_page, dpi):
        # A long PDF can introduce fresh subsets on every page.
        if len(self.fonts) > 24:
            self.fonts.clear()
        page = self.doc[one_based_page - 1]
        if (page.rotation or page.first_annot or page.first_widget
                or max(page.rect.width, page.rect.height) > 4000
                or page.rect.get_area() > 2_000_000):
            return None
        if any(kind not in ("fill-text", "ignore-text") for kind, _ in page.get_bboxlog()):
            return None
        sources = defaultdict(set)
        page_fonts = page.get_fonts()
        if len(page_fonts) > 12:
            return None
        for xref, extension, _, base, *_ in page_fonts:
            sources[base].add(xref)
            if extension == "ttf":
                # MuPDF traces may name a font by its internal PostScript name
                # even when the PDF resource uses a different BaseFont name.
                if xref not in self.postscript_names:
                    data = self.doc.extract_font(xref)[3]
                    with TTFont(BytesIO(data), lazy=True) as embedded:
                        names = embedded.get("name")
                        self.postscript_names[xref] = names.getDebugName(6) if names else None
                alias = self.postscript_names[xref]
                if alias:
                    sources[alias].add(xref)
        spans = page.get_texttrace()
        if sum(len(s["chars"]) for s in spans) > 16000:
            return None
        # Structured text reports the geometric mean of the horizontal and
        # vertical scales. Trace reports the horizontal size for upright glyphs.
        sizes = defaultdict(set)
        for block in page.get_text("rawdict", flags=0)["blocks"]:
            for line in block.get("lines", ()):
                for span in line["spans"]:
                    for ch in span["chars"]:
                        sizes[span["font"], ch["origin"]].add(span["size"])
        rows = defaultdict(list)
        with fitz.open() as proof:
            replica = proof.new_page(width=page.rect.width, height=page.rect.height)
            shape = replica.new_shape()
            installed = set()
            for span in spans:
                if span["type"] == 3 or span["opacity"] == 0:
                    continue
                color = np.asarray(span["color"])
                if (span["type"] != 0 or span["opacity"] != 1 or np.any(color != 0)
                    or tuple(span["dir"]) != (1, 0) or span["wmode"] != 0):
                    return None
                refs = sources[span["font"]]
                if len(refs) != 1:
                    return None
                xref = next(iter(refs))
                if xref not in self.fonts:
                    _, _, _, data = self.doc.extract_font(xref)
                    self.fonts[xref] = MatchingFont(data, self.reference) if data else None
                model = self.fonts[xref]
                if model:
                    fontname = f"Visual{xref}"
                    if xref not in installed:
                        proof_xref = replica.insert_font(fontname=fontname, fontbuffer=model.data)
                        # PyMuPDF otherwise rebuilds this table for each larger private-use code.
                        proof.get_char_widths(proof_xref, limit=0xE000 + model.count)
                        installed.add(xref)
                elif span["font"] == "Courier":
                    fontname = "cour"
                else:
                    return None
                for _, gid, (x, y), bbox in span["chars"]:
                    box = fitz.Rect(bbox)
                    if not page.rect.intersects(box):
                        continue
                    if not page.rect.contains(box):
                        return None
                    char = model.identify(gid) if model else self.courier_map.get(gid)
                    if (char is None or unicodedata.combining(char)
                            or unicodedata.bidirectional(char) in ("R", "AL", "AN")):
                        return None
                    drawn = chr(0xE000 + gid) if model else char
                    observed = sizes[span["font"], (x, y)]
                    if len(observed) != 1 or span["size"] <= 0:
                        return None
                    vertical_size = next(iter(observed)) ** 2 / span["size"]
                    stretch = fitz.Matrix(1, vertical_size / span["size"])
                    shape.insert_text((x, y), drawn, fontname=fontname, fontsize=span["size"],
                                      morph=(fitz.Point(x, y), stretch))
                    rows[round(y, 1)].append((x, char, box, span["size"]))
            shape.commit()
            if not installed or not rows or not self._same_pixels(page, replica):
                return None
        return self._words(rows, one_based_page, dpi)

    @staticmethod
    def _same_pixels(page, replica):
        def pixels(p):
            pix = p.get_pixmap(matrix=fitz.Matrix(2, 2), colorspace=fitz.csGRAY, alpha=False)
            return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
        actual, expected = pixels(page), pixels(replica)
        if actual.shape != expected.shape:
            return False
        # Compare locally so that one clipped word cannot disappear into the page average.
        for top in range(0, actual.shape[0], 24):
            for left in range(0, actual.shape[1], 24):
                a = actual[top:top+24, left:left+24]
                e = expected[top:top+24, left:left+24]
                if np.array_equal(a, e):
                    continue
                err = np.abs(a.astype(np.int16) - e).sum()
                ink = (255 - np.minimum(a, e)).sum()
                if err > .12 * ink + 48:
                    return False
        return True

    @staticmethod
    def _words(rows, page_number, dpi):
        output = [TSV_HEADER]
        last_bottom = None
        paragraph = 1
        previous_extent = None
        for line_num, (_, items) in enumerate(sorted(rows.items()), 1):
            items.sort(key=lambda i: i[0])
            top = min(i[2].y0 for i in items)
            if last_bottom is not None and top < last_bottom - 1:
                return None
            extent = (items[0][2].x0, max(i[2].x1 for i in items))
            if previous_extent and (extent[0] > previous_extent[1] or extent[1] < previous_extent[0]):
                return None
            previous_extent = extent
            if last_bottom is not None and top - last_bottom > items[0][3]:
                paragraph += 1
            last_bottom = max(i[2].y1 for i in items)
            words = []
            word = []
            previous = None
            for x, ch, box, size in items:
                gap = x - previous.x1 if previous else 0
                if previous and (gap > 1.5 * size or x < previous.x0 + .05 * size):
                    return None
                if ch == " " or gap > .18 * size:
                    if word:
                        words.append(word)
                        word = []
                if ch != " ":
                    word.append((ch, box))
                previous = box
            if word:
                words.append(word)
            for number, word in enumerate(words, 1):
                bounds = fitz.Rect(word[0][1])
                for _, box in word[1:]:
                    bounds |= box
                scale = dpi / 72
                x, y = math.floor(bounds.x0 * scale), math.floor(bounds.y0 * scale)
                w, h = math.ceil(bounds.x1 * scale) - x, math.ceil(bounds.y1 * scale) - y
                text = "".join(ch for ch, _ in word)
                output.append(f"5\t{page_number}\t1\t{paragraph}\t{line_num}\t{number}\t{x}\t{y}\t{w}\t{h}\t-1\t{text}")
        return "\n".join(output) + "\n" if len(output) > 1 else None
