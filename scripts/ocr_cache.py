"""Run local tools and optionally reuse Tesseract word coordinates between searches."""

import hashlib
import json
import os
from functools import lru_cache
from pathlib import Path
import re
import subprocess
import tempfile


def run_tool(args):
    try:
        result = subprocess.run(
            args, capture_output=True, env={**os.environ, "LC_ALL": "C"}
        )
    except FileNotFoundError as error:
        raise ValueError(f"Missing command {args[0]}. Install its package and retry.") from error
    if result.returncode:
        detail = result.stderr.decode("utf-8", "replace").strip()
        raise ValueError(f"{args[0]} failed: {detail or result.returncode}")
    return result.stdout.decode("utf-8", "replace")


@lru_cache(maxsize=8)
def engine_settings(language):
    # A model replacement can change results even when the binary version is unchanged.
    listing = run_tool(["tesseract", "--list-langs"])
    match = re.search(r'^List of available languages in "([^"]+)"', listing, re.MULTILINE)
    directory = Path(match.group(1)) if match else None
    models = []
    for name in language.split("+"):
        model = directory / (name + ".traineddata") if directory else None
        if model and model.is_file():
            stat = model.stat()
            models.append((str(model.resolve()), stat.st_size, stat.st_mtime_ns))
    return json.dumps(["tsv-v1", run_tool(["tesseract", "--version"]), language,
                       os.environ.get("TESSDATA_PREFIX"), models]).encode()


def load_words(image_path, language, page, cache_dir=None):
    command = ["tesseract", str(image_path), "stdout", "-l", language, "tsv"]
    destination = None
    if cache_dir is not None:
        cache_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        digest = hashlib.sha256(engine_settings(language))
        with image_path.open("rb") as image:
            for chunk in iter(lambda: image.read(1 << 20), b""):
                digest.update(chunk)
        destination = cache_dir / (digest.hexdigest() + ".tsv")
        if destination.is_file():
            return destination.read_text(encoding="utf-8")

    content = run_tool(command)
    if not content.startswith("level\tpage_num\t") or not content.partition("\n")[0].endswith("\ttext"):
        raise ValueError(f"Tesseract returned no word table for page {page}. Check its TSV configuration.")
    if destination is not None:
        with tempfile.NamedTemporaryFile(dir=cache_dir, delete=False) as pending:
            temporary = Path(pending.name)
            try:
                pending.write(content.encode("utf-8"))
                pending.close()
                temporary.replace(destination)
            finally:
                temporary.unlink(missing_ok=True)
    return content
