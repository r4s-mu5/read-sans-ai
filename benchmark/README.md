# Recovery benchmark

The original scene in [scene.txt](scene.txt) contains two speakers, a diacritic in MÁRA, curly quotation marks, a curly apostrophe, and a date. Page 1 is a cover and page 2 holds the scene.

## Reproduce the synthetic test

Run this from the skill directory. The generator needs Python, PyMuPDF, fontTools, and a DejaVu Sans TrueType file. The OCR baseline needs Tesseract with English data. The reader needs its own dependencies as listed in the skill.

```sh
python -m pip install PyMuPDF fonttools
python benchmark/make_fixtures.py
python benchmark/evaluate.py --reader scripts/read_document.py
```

Pass `--font /path/to/DejaVuSans.ttf` to the generator if your font lives elsewhere. Both synthetic PDFs embed the font and use a seeded PDF character-ID assignment with a custom CID-to-glyph map. A separate ToUnicode map yields the wrong ASCII text. The evaluator checks that page 2 renders pixel-for-pixel identically while the extracted text differs between files. The generator also writes an ordinary `source.pdf` for authentic export testing.

CER is Levenshtein edits divided by reference character count after removing the page marker and folding whitespace. Case, punctuation, and diacritics remain in the comparison. The exact columns count distinct expected names, full quotations, and dates as literal substrings with word boundaries. Plain Tesseract uses English OCR on a 300 DPI rendering of page 2.

## Reproduce an authentic Sans AI export

1. Open the Sans AI extension and select **PDF**.
2. Upload the generated `benchmark/generated/source.pdf`. Save the protected PDF from the extension. Repeat the export independently for a second sample.
3. Check that page 2 looks like the supplied scene. Extract text from page 2 with `pdftotext -f 2 -l 2` and compare the two exports to check whether their underlying text differs.
4. Run `python scripts/read_document.py protected.pdf --pages 2` for each actual download. Compare against `scene.txt` and against Tesseract run on a 300 DPI rendering of page 2.

For the pasted-only case, copy page 2 of a protected PDF into a plain-text editor and save the result as UTF-8. Compare against the scene to record what survived the copy. A visual reference such as the original PDF or a screenshot is the input to the image-based reader.

## Observed results

Using Tesseract 5.5.0 with English data and Poppler 26.05.0, the reader and the plain OCR baseline each had 0.71% character error on both synthetic exports. Each recovered three of three quotations, one of one date, and one of two names. Both occurrences of MÁRA lost their accent. Direct extraction had 81.98% and 78.09% character error respectively.

The native extraction numbers above measure the scrambled PDF text layer on the **two synthetic fixtures**. They serve as a baseline for comparison with the rendered page. A high error rate is expected when copy and paste yield different characters from the visible letters. The OCR rows measure the reader’s transcription error.

On these synthetic files, the embedded DejaVu font retains a character map. Following each PDF character ID to its glyph and consulting the original character map recovered the fixture text exactly in a diagnostic check. The two tested 4.5.8 exports embedded subsets without meaningful glyph names or a Unicode character map in the font. Their PDF Unicode maps yielded private-use characters. A font-table shortcut that succeeds on these fixtures therefore needs independent validation on actual exports.

For an additional test, we passed the ordinary source PDF through the parser and writer from RMIT’s published Sans AI 4.5.8 extension twice, using its bundled font in a local Node harness. Both outputs retained the dialogue visibly. OCR recovered both dialogue lines in each output but lost the accent on MÁRA in both and read the last digit of the year as a closing parenthesis in one. At 60 DPI, OCR also dropped the initial letter of the first spoken line. Use the original PDF or a clearer capture when exact quotations matter. These observations cover one English-language scene.

## Host compatibility

The portable `read-sans-ai/` layout passed the independent `skills-ref` 0.1.1 validator and appeared in its generated skill-discovery prompt. The CLI ran under Python 3.13.5 from an unrelated working directory with a clean environment and spaces in the input, output, and installation paths. Tests covered a protected PDF, a retained page image, and a JPEG. These checks cover packaging and local tool execution. Model-specific transcription quality depends on the model and its inputs.

Google Gemini CLI 0.72.0 listed the skill as enabled from a clean user profile. This tested native discovery. No Gemini model invocation was part of that check.


## Local lookup

A 12-page test generated with the 4.5.8 PDF engine contained a reference code on page 7. The full transcript took 3,176 text tokens with the `o200k_base` tokenizer. Searching for the reference code with `--context 0` returned a page marker and one line in 16 tokens. Reading page 7 in full took 287 tokens. These counts measure the reader’s stdout. The first unscoped search still rendered and recognized all 12 pages. A second search with the same cache reused the OCR results.

On the two scene exports, searching for “receipt” with `--context 0 --crop-dir review` produced a 1,208 × 79 pixel image for each hit from 2,550 × 3,300 pixel pages. A search for MÁRA located the name even where English OCR read MARA. The crop is the evidence for the accent or the date.

On a 12-page Sans AI 4.5.8 export with one hit on the last page, deferring full-resolution renders reduced the count from 12 to 1. The 675 × 76 evidence crop was pixel-identical. With the new glyph scorer and deferred rendering, median CLI wall time across three runs fell from 7.97 s to 2.69 s. A query with no hit used zero full-resolution renders and went from 7.67 s to 2.39 s. Font matching still verified all 12 pages in each run. Full transcription with the new scorer went from 2.56 s to 2.27 s with identical stdout.

On the same export, five lookups with `--context 0` took 9.95 s in separate invocations and 2.36 s with repeated `--find` options, measured as the median of three trials. The queries included a hit on the last page, a miss, and recurring words that reached the match limit. The batch ran one verification pass and returned the same results per query.

## Font-assisted PDF reading

[holdout.json](holdout.json) contains three original documents and their exact fields. The dispatch note and garden note take one page each. The notebook takes two. We exported each source twice through the Sans AI 4.5.8 PDF writer with its regular template. Each pair had different native text. The reader received only the protected PDF and the extension's local template directory. The scorer alone received the answer key.

| Method | Character edits / 3,554 | Exact codes | Exact dates | Exact accented fields |
| --- | ---: | ---: | ---: | ---: |
| 300 DPI English OCR | 41 (1.15%) | 4/10 | 7/8 | 0/8 |
| Font matching | 0 | 10/10 | 8/8 | 8/8 |

Fresh CLI processes took a median of 0.78 s per protected export with the template directory and 1.27 s with OCR, including startup. Each export ran three times without an OCR cache. These figures are the median of the six per-export medians. On the two OCR controls, enabling the font option added about 0.3 s.

Counts include both exports of each source. We removed page markers, normalized Unicode to NFC and folded whitespace for scoring. We kept case, punctuation, and diacritics. Fresh exports of the dispatch note using the italic and sans-serif templates also matched the original text. Scanned and ordinary text controls took the OCR path and matched their originals. These fixtures cover single-column Latin text.

To repeat the check, typeset the `pages` from the answer key, export each PDF twice with Sans AI, then run each export with and without `--reference-font /path/to/extension/fonts`. Compare the normalized transcript with the joined source paragraphs. Search each exact field within word boundaries. For a check without the extension, run `python3 -m unittest discover -s tests -p test_font_reader.py`. The tests generate a labelled TrueType font and a PDF with misleading character mappings, shuffled glyph placement, hidden text and clipping.

The Rust project [scrape-sans-ai](https://github.com/cxnmai/scrape-sans-ai/tree/dbc678bf37d5538f7e85e2c1c5f83be301b67bcb) matches outline samples against three templates. That prompted testing the three styles here. This reader compares rasterized glyphs, then checks the page rendering before returning a transcript.
