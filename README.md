![read-sans-ai — encoded marks beside the readable project name](assets/banner.png)

Read [Sans AI](https://www.rmit.edu.au/about/schools-colleges/media-and-communication/industry/sans-ai) PDFs and screenshots. Sans AI changes the codes behind the letters. This reader renders the page, runs Tesseract on the pixels, and writes a page-numbered transcript to stdout. The CLI runs offline and needs no model or API key.

### Read a page

Install Python 3, Tesseract with the language data you need, and Poppler for PDF input. On Debian or Ubuntu:

```sh
sudo apt install python3 tesseract-ocr tesseract-ocr-eng poppler-utils
```

From the project directory:

```sh
python3 scripts/read_document.py scene.pdf --pages 2 --render-dir review
python3 scripts/read_document.py screenshot.png > transcript.txt
```

The first command prints a transcript headed `[Page 2]` and saves `review/page-2.png`. Use a fresh directory for each run. Omit `--pages` to read the whole PDF, or pass a range such as `2-4`. PDF output uses the visible CropBox. Image inputs can be JPEG or single-frame PNG. JPEGs with EXIF rotation or mirroring need Pillow so OCR and evidence crops share the displayed orientation. English is the default. Use `--language` with a code from `tesseract --list-langs`.

### Find a passage

```sh
python3 scripts/read_document.py scene.pdf --find receipt --pages 2 --context 0 --crop-dir review
python3 scripts/read_document.py scene.pdf --find "tide" --cache-dir ocr-cache
```

Search prints up to five matches with one neighboring line on either side by default. Use `--max-matches` to adjust the limit. `--context 0` returns the matched lines. Matching folds accents and case, so a search for MÁRA can find an OCR reading of MARA. A search miss can also mean the OCR missed the word. Try nearby text when checking an uncertain name or date.

Add `--literal` to preserve case, accents, and punctuation when searching for a code or exact spelling. For example, `--find "VA-391" --literal` distinguishes it from `VA_391`. Literal search treats spacing between words and across line wraps as a single space.

Repeat `--find` to search for several passages in one pass.

```sh
python3 scripts/read_document.py scene.pdf --find receipt --find "tide" --context 0
```

The reader processes each page once. Results are grouped in query order under `[Query N]`, and the match limit applies to each query. With `--crop-dir`, batch crop names start with `query-N-`. A single query uses the usual page markers and crop names.

Install Pillow (`python3 -m pip install Pillow`) to save padded PNG crops of matching passages. Use an optional private OCR cache for follow-up queries. It stores recognized words and positions on disk. Cached PDF pages still need rendering. For a suspect field, retry its page at `--dpi 225` and inspect the crop.

### Read one column or region

```sh
python3 scripts/read_document.py scene.pdf --pages 2 --region 50,0,100,100 --find "BLUE-338"
```

`--region LEFT,TOP,RIGHT,BOTTOM` uses percentages of the displayed page or image, measured from its top-left corner. The example sends the right half to OCR. Results keep the original page number, and evidence crops use the selected region. Region selection needs Pillow and uses Poppler's `pdftocairo` for PDF input. Add `--render-dir` to retain the full PDF page.

### Read a PDF with the matching font

Pass the `fonts/` directory from your local Sans AI extension to compare the regular, italic and sans-serif templates. You can also pass a single labelled TTF when you know the style. A PDF's scrambled embedded subset is unsuitable as the reference. Install the optional packages in the Python environment that runs the reader:

```sh
python3 -m pip install PyMuPDF fonttools numpy Pillow
python3 scripts/read_document.py scene.pdf --reference-font /path/to/extension/fonts --pages 2 --find receipt --context 0
```

The reader compares visible glyph shapes with the labelled template, reuses matches within each embedded font, and checks the reconstructed page against a rendering. The matching path handles simple horizontal, left-to-right black text. Ambiguous shapes, scans and unsupported layouts go through the ordinary OCR path. The method used for each page appears on stderr, so stdout can go straight to an agent. The template stays local. Use OCR for screenshots and when the template is unavailable.

For pages verified by font matching, the reader renders a full-resolution image only when it needs an evidence crop or you request `--render-dir`. Region selection uses OCR on the selected area.

### Use it with an agent

| Host capability | Input |
| --- | --- |
| Agent Skills client | Place [SKILL.md](SKILL.md) and `scripts/` together in a skill directory named `read-sans-ai`. A client with shell access can invoke the reader. |
| Image input, including a cloud chat | Supply a screenshot or rendered PDF page with the question. The instructions in `SKILL.md` also work as ordinary Markdown. |
| Text input only | Run the CLI where the document lives and pass its stdout to the model. Include the page markers. Exact quotations need a visual check. |

Gemini CLI 0.72.0 discovered this skill in its user skills directory. From the project root:

```sh
dest="$HOME/.gemini/skills/read-sans-ai"
mkdir -p "$dest/scripts"
cp SKILL.md "$dest/"
cp scripts/*.py "$dest/scripts/"
gemini skills list
```

For Claude Code, use `.claude/skills/read-sans-ai/` inside the project. [Claude Code skill directories](https://code.claude.com/docs/en/skills)

For a web page, capture the passage after its font has loaded. Scrambled clipboard text alone is insufficient. [Agent Skills format](https://agentskills.io/specification)

### Accuracy

In two exports of the same scene from the Sans AI 4.5.8 PDF engine, OCR recovered both dialogue lines. It read *MÁRA* as *MARA* twice and misread the year once. Both details were legible in the page images. On six further exports of three documents, the font-assisted reader made zero character errors across 3,554 reference characters after whitespace normalization. English OCR made 41. The [benchmark](benchmark/README.md) includes the source texts, exact-field counts and scoring procedure.

[MIT license](LICENSE). The RMIT font is distributed separately.
