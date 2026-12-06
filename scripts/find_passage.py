"""Find token sequences in Tesseract TSV and locate their visible context."""
from bisect import bisect_left, bisect_right
import csv
from dataclasses import dataclass
import io
from itertools import groupby
import math
import os
import re
import unicodedata


WORD_CONNECTORS = frozenset("-‐‑/.'’")


def tokens(text):
    folded = unicodedata.normalize("NFD", text.casefold())
    plain = "".join(char for char in folded if not unicodedata.combining(char))
    return re.findall(r"[^\W_]+", plain)


@dataclass
class Word:
    text: str
    confidence: float
    box: tuple


def parse_lines(tsv):
    rows = csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE)
    fields = "level block_num par_num line_num left top width height conf text".split()
    if not set(fields).issubset(rows.fieldnames or ()):
        raise ValueError("Invalid OCR TSV header.")
    lines = []
    last_key = None
    for row in rows:
        try:
            if row["level"] != "5":
                continue
            if row["text"] is None or None in row:
                raise ValueError
            key = tuple(int(row[k]) for k in ("block_num", "par_num", "line_num"))
            x, y, w, h = (int(row[k]) for k in ("left", "top", "width", "height"))
            confidence = float(row["conf"])
            if min(x, y) < 0 or min(w, h) <= 0 or not math.isfinite(confidence):
                raise ValueError
        except (ValueError, TypeError) as error:
            raise ValueError(f"Invalid OCR TSV at row {rows.line_num}.") from error
        if key != last_key:
            lines.append((key[:2], []))
            last_key = key
        lines[-1][1].append(Word(row["text"], confidence, (x, y, x + w, y + h)))
    return lines


def crop_image(image_path, words, destination):
    try:
        from PIL import Image
    except ImportError as error:
        raise ValueError("Install Pillow to save evidence crops.") from error
    with Image.open(image_path) as image:
        left, top, right, bottom = zip(*(word.box for word in words))
        box = (max(0, min(left) - 16), max(0, min(top) - 16),
               min(image.width, max(right) + 16), min(image.height, max(bottom) + 16))
        if box[0] >= box[2] or box[1] >= box[3]:
            raise ValueError("OCR bounds do not overlap this page.")
        target = destination
        suffix = 2
        while True:
            try:
                descriptor = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                target = destination.with_name(f"{destination.stem}-{suffix}{destination.suffix}")
                suffix += 1
            else:
                break
        try:
            with os.fdopen(descriptor, "wb") as output:
                image.crop(box).save(output, format="PNG")
        except BaseException:
            target.unlink(missing_ok=True)
            raise
        return target


def tolerant_matches(lines, query):
    index = [(token, i, word) for i, (_, words) in enumerate(lines)
             for word in words for token in tokens(word.text)]
    for start, (token, first_line, _) in enumerate(index):
        if token != query[0]:
            continue
        match = index[start:start + len(query)]
        if [item[0] for item in match] != query:
            continue
        last_line = match[-1][1]
        if lines[first_line][0] == lines[last_line][0]:
            yield [(line, word) for _, line, word in match]


def is_word_character(char):
    return char.isalnum() or char == "_" or unicodedata.category(char).startswith("M")


def has_word_neighbor(text, offset, direction):
    if not 0 <= offset < len(text):
        return False
    char = text[offset]
    if is_word_character(char):
        return True
    # A connector extends an identifier only when a word continues past it.
    following = offset + direction
    return (
        char in WORD_CONNECTORS
        and 0 <= following < len(text)
        and is_word_character(text[following])
    )


def literal_matches(lines, query):
    query = " ".join(query.split())
    if not query:
        return
    require_left_boundary = is_word_character(query[0])
    require_right_boundary = is_word_character(query[-1])
    starts_with_connector = (
        len(query) > 1 and query[0] in WORD_CONNECTORS and is_word_character(query[1])
    )
    ends_with_connector = (
        len(query) > 1 and query[-1] in WORD_CONNECTORS and is_word_character(query[-2])
    )

    for _, paragraph in groupby(enumerate(lines), key=lambda item: item[1][0]):
        words = []
        index = []
        ends = []
        end = 0
        for line, (_, line_words) in paragraph:
            for word in line_words:
                text = " ".join(word.text.split())
                if not text:
                    continue
                words.append(text)
                index.append((line, word))
                end += len(text)
                ends.append(end)
                end += 1
        text = " ".join(words)
        start = text.find(query)
        while start != -1:
            end = start + len(query)
            left_ok = not (
                require_left_boundary and has_word_neighbor(text, start - 1, -1)
                or starts_with_connector and start > 0 and is_word_character(text[start - 1])
            )
            right_ok = not (
                require_right_boundary and has_word_neighbor(text, end, 1)
                or ends_with_connector and end < len(text) and is_word_character(text[end])
            )
            if left_ok and right_ok:
                first_word = bisect_right(ends, start)
                last_word = bisect_left(ends, end)
                yield index[first_word:last_word + 1]
            start = text.find(query, start + 1)


def report_matches(
    tsv, query, context, limit, image_path, page, crop_dir, *,
    literal=False, lazy_render=None,
):
    return report_page_matches(parse_lines(tsv), query, context, limit, image_path,
                               page, crop_dir, literal=literal, lazy_render=lazy_render)


def report_page_matches(
    lines, query, context, limit, image_path, page, crop_dir, *,
    literal=False, lazy_render=None, output=None, crop_prefix="",
):
    matches = literal_matches(lines, query) if literal else tolerant_matches(lines, query)
    found = 0
    last_span = None
    for match in matches:
        first_line, last_line = match[0][0], match[-1][0]
        span = (first_line, last_line)
        if span == last_span:
            continue
        last_span = span
        region = lines[max(0, first_line-context):last_line+context+1]
        found += 1
        print(f"[Page {page}, match {found}]", file=output)
        for _, words in region:
            line = " ".join(word.text for word in words)
            if len(line) > 1000:
                # Keep the actual hit in view even if OCR merged several columns.
                hits = {id(word) for _, word in match}
                anchor = next((i for i, word in enumerate(words) if id(word) in hits), 0)
                offset = sum(len(word.text) + 1 for word in words[:anchor])
                begin = max(0, offset - 160)
                line = ("… " if begin else "") + line[begin:begin + 1000] + (" …" if begin + 1000 < len(line) else "")
            print(line, file=output)
        if any(0 <= word.confidence < 70 for _, word in match):
            print("Low OCR confidence in the match. Verify the visible characters.", file=output)
        if crop_dir is not None:
            if image_path is None and lazy_render is not None:
                image_path = lazy_render()
            dest = crop_dir / f"{crop_prefix}page-{page}-match-{found}.png"
            dest = crop_image(image_path, [word for _, words in region for word in words], dest)
            print(f"Crop: {dest}", file=output)
        if found == limit:
            break
    return found
