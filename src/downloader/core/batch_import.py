"""Batch URL extraction and parsing utilities for .txt, .csv, and clipboard text."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Iterable

from downloader.config import SUPPORTED_URL_PREFIXES


def is_supported_media_url(text: str) -> bool:
    """Return True if text is a single supported media URL without whitespace."""
    cleaned = (text or "").strip()
    return bool(
        cleaned
        and not any(ch.isspace() for ch in cleaned)
        and cleaned.startswith(SUPPORTED_URL_PREFIXES)
    )


def extract_valid_urls(candidates: Iterable[str]) -> list[str]:
    """Strip whitespace, filter http(s) URLs, ignore comments, and deduplicate preserving order."""
    seen: set[str] = set()
    urls: list[str] = []
    for raw in candidates:
        item = (raw or "").strip()
        if not item or item.startswith("#"):
            continue
        if item.startswith(("http://", "https://")) and item not in seen:
            seen.add(item)
            urls.append(item)
    return urls


def parse_urls_from_text(raw: str) -> list[str]:
    """Parse newline- or whitespace-separated URLs from text, ignoring '#' comments."""
    if not raw:
        return []
    candidates: list[str] = []
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        # Strip inline trailing comments like "https://... # note"
        if " #" in stripped:
            stripped = stripped.split(" #", 1)[0].strip()
        candidates.append(stripped)
    return extract_valid_urls(candidates)


def parse_urls_from_file(path: Path | str) -> list[str]:
    """Read a .txt or .csv file and extract deduplicated valid media URLs."""
    file_path = Path(path)
    if file_path.suffix.lower() == ".csv":
        candidates: list[str] = []
        with file_path.open("r", encoding="utf-8-sig", errors="replace", newline="") as handle:
            reader = csv.reader(handle)
            for row in reader:
                for cell in row:
                    candidates.append(cell)
        return extract_valid_urls(candidates)

    content = file_path.read_text(encoding="utf-8-sig", errors="replace")
    return parse_urls_from_text(content)
