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
