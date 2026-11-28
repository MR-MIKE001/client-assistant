"""Download model files from Hugging Face (and the llama.cpp runtime) and verify them.

    uv run python scripts/fetch_models.py [--group llm stt tts] [--dest models]

Every file is pinned to a repository commit and a SHA-256 checksum in ``models.manifest.json``.
A file that does not match is deleted and the script stops with an error.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.request
import zipfile
from collections.abc import Callable
from fnmatch import fnmatch
from pathlib import Path
from typing import Any

MANIFEST = Path(__file__).with_name("models.manifest.json")
CHUNK = 1 << 20
Opener = Callable[[urllib.request.Request], Any]


class ChecksumError(Exception):
    pass


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def url_for(entry: dict[str, Any]) -> str:
    if "url" in entry:
        url = str(entry["url"])
        if not url.startswith("https://"):
            raise ValueError("only https downloads are allowed")
        return url
    return f"https://huggingface.co/{entry['repo']}/resolve/{entry['revision']}/{entry['file']}"


def safe_destination(dest: Path, relative: str) -> Path:
    target = (dest / relative).resolve()
    if not target.is_relative_to(dest.resolve()):
        raise ValueError(f"manifest path escapes the models folder: {relative}")
    return target


def _open(request: urllib.request.Request) -> Any:
    return urllib.request.urlopen(request, timeout=60)  # noqa: S310 - https URL built above


def fetch(entry: dict[str, Any], dest: Path, opener: Opener = _open) -> str:
    """Fetch one file. Returns 'present' or 'downloaded'. Raises ChecksumError on mismatch."""
    target = safe_destination(dest, entry["dest"])
    if target.is_file() and sha256_of(target) == entry["sha256"]:
        return "present"
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    for attempt in range(5):
        have = part.stat().st_size if part.is_file() else 0
        if have >= entry["size"]:
            break
        request = urllib.request.Request(url_for(entry))  # noqa: S310
        if have:
            request.add_header("Range", f"bytes={have}-")
        try:
            with opener(request) as response:
                resumed = have > 0 and getattr(response, "status", 200) == 206
                with part.open("ab" if resumed else "wb") as out:
                    while chunk := response.read(CHUNK):
                        out.write(chunk)
        except OSError as exc:
            print(f"  connection problem ({exc}); retry {attempt + 1} of 5", flush=True)
    actual = sha256_of(part) if part.is_file() else "missing"
    if actual != entry["sha256"]:
        part.unlink(missing_ok=True)
        raise ChecksumError(f"{entry['dest']}: expected {entry['sha256']}, got {actual}")
    part.replace(target)
    return "downloaded"


def extract(entry: dict[str, Any], dest: Path) -> None:
    """Unpack only the listed files of a verified archive, flat, into ``extract_to``."""
    folder = safe_destination(dest, entry["extract_to"])
    folder.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(safe_destination(dest, entry["dest"])) as archive:
        for member in archive.infolist():
            name = Path(member.filename).name
            if not member.is_dir() and any(fnmatch(name, p) for p in entry["extract"]):
                (folder / name).write_bytes(archive.read(member))


def load_manifest(path: Path = MANIFEST) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))["files"]
    return entries


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", type=Path, default=Path(__file__).resolve().parents[1] / "models")
    parser.add_argument("--group", nargs="*", default=["llm", "stt", "tts"])
    args = parser.parse_args(argv)
    for entry in load_manifest():
        if entry["group"] not in args.group:
            continue
        print(f"{entry['dest']} ({entry['size'] / 1e6:.0f} MB)", flush=True)
        try:
            print(f"  {fetch(entry, args.dest)}, checksum verified", flush=True)
            if "extract_to" in entry:
                extract(entry, args.dest)
        except ChecksumError as exc:
            print(f"CHECKSUM MISMATCH, stopping: {exc}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
