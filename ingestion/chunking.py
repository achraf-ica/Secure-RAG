"""Heading-aware markdown chunking.

Each chunk keeps the document title and its section heading as a prefix, so a chunk
read in isolation still says what it is about (helps both BM25 and embeddings).
Phase 7 will tune max_chars / overlap; these defaults are the baseline.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

DEFAULT_MAX_CHARS = 1200
DEFAULT_OVERLAP = 150

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")


@dataclass(frozen=True)
class Chunk:
    index: int
    text: str
    heading: str


def _sections(markdown: str) -> tuple[str, list[tuple[str, str]]]:
    """Split into (title, [(heading, body), ...]). Text before any '##' is the intro."""
    title, current, buf, sections = "", "", [], []
    for line in markdown.splitlines():
        m = _HEADING.match(line)
        if m and len(m.group(1)) == 1 and not title:
            title = m.group(2).strip()
            continue
        if m:
            if "".join(buf).strip():
                sections.append((current, "\n".join(buf).strip()))
            current, buf = m.group(2).strip(), []
        else:
            buf.append(line)
    if "".join(buf).strip():
        sections.append((current, "\n".join(buf).strip()))
    return title, sections


def _windows(text: str, max_chars: int, overlap: int) -> list[str]:
    """Split long text on paragraph/sentence boundaries into overlapping windows."""
    if len(text) <= max_chars:
        return [text]
    pieces = re.split(r"(?<=\n\n)|(?<=[.!?])\s+", text)
    out, cur = [], ""
    for piece in pieces:
        if cur and len(cur) + len(piece) + 1 > max_chars:
            out.append(cur.strip())
            cur = cur[-overlap:] if overlap else ""
        cur = f"{cur} {piece}" if cur else piece
        while len(cur) > max_chars:  # a single huge piece: hard split
            out.append(cur[:max_chars].strip())
            cur = cur[max_chars - overlap :]
    if cur.strip():
        out.append(cur.strip())
    return out


def chunk_markdown(
    markdown: str, max_chars: int = DEFAULT_MAX_CHARS, overlap: int = DEFAULT_OVERLAP
) -> list[Chunk]:
    if overlap >= max_chars:
        raise ValueError("overlap must be smaller than max_chars")
    title, sections = _sections(markdown)
    chunks: list[Chunk] = []
    for heading, body in sections:
        prefix = " > ".join(p for p in (title, heading) if p)
        for window in _windows(body, max_chars, overlap):
            text = f"{prefix}\n\n{window}" if prefix else window
            chunks.append(Chunk(index=len(chunks), text=text, heading=heading))
    return chunks
