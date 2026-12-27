"""Structure-aware chunking that keeps provenance (headings, offsets, pages)."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

from app.knowledge.text import token_count

HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
FENCE_RE = re.compile(r"^\s*(```|~~~)")
TABLE_ROW_RE = re.compile(r"^\s*\|")
LIST_ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
NUMBERED_HEADING_RE = re.compile(r"^\s*\d+(?:\.\d+)*[.)]?\s+[A-Z][^.!?]{2,78}$")
CAPS_HEADING_RE = re.compile(r"^\s*[A-Z][A-Z0-9 /&(),\-]{3,70}\s*$")


@dataclass
class ChunkDraft:
    chunk_index: int
    heading_path: str
    section_title: str | None
    content: str
    char_start: int
    char_end: int
    page_number: int | None
    token_count: int
    checksum: str
    metadata: dict = field(default_factory=dict)


def _checksum(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _split_long_block(text: str, max_chars: int, overlap: int) -> list[tuple[str, int, int]]:
    """Split one oversized block on line/sentence/word boundaries with overlap."""
    parts: list[tuple[str, int, int]] = []
    start = 0
    length = len(text)
    while start < length:
        end = min(length, start + max_chars)
        if end < length:
            window = text[start:end]
            cut = -1
            for sep in ("\n", ". ", "; ", " "):
                pos = window.rfind(sep)
                if pos >= max_chars // 2:
                    cut = start + pos + len(sep)
                    break
            if cut > start:
                end = cut
        piece = text[start:end].strip()
        if piece:
            lead = len(text[start:end]) - len(text[start:end].lstrip())
            trail = len(text[start:end]) - len(text[start:end].rstrip())
            parts.append((piece, start + lead, end - trail))
        if end >= length:
            break
        next_start = max(end - overlap, start + 1)
        while next_start < end and not text[next_start - 1].isspace():
            next_start += 1
        start = min(next_start, length)
    return parts


def _pack_blocks(
    blocks: list[tuple[str, int, int, str]],
    max_chars: int,
    overlap: int,
) -> list[tuple[str, int, int, str]]:
    """Pack blocks (text, start, end, kind) into chunk windows up to max_chars."""
    chunks: list[tuple[str, int, int, str]] = []
    current: list[tuple[str, int, int, str]] = []
    current_len = 0

    def flush() -> None:
        nonlocal current, current_len
        if not current:
            return
        text = "\n\n".join(block[0] for block in current).strip()
        if text:
            chunks.append((text, current[0][1], current[-1][2], current[0][3]))
        current = []
        current_len = 0

    for block_text, start, end, kind in blocks:
        block_len = len(block_text)
        if block_len > max_chars:
            flush()
            for piece, p_start, p_end in _split_long_block(block_text, max_chars, overlap):
                chunks.append((piece, start + p_start, start + p_end, kind))
            continue
        if current and current_len + block_len + 2 > max_chars:
            previous_text, previous_start, _, _ = current[0]
            flush()
            if overlap > 0 and len(previous_text) > overlap * 2:
                tail = previous_text[-overlap:]
                space = tail.find(" ")
                if space != -1:
                    tail = tail[space + 1 :]
                tail = tail.strip()
                if tail and len(tail) + block_len + 2 <= max_chars:
                    current.append((tail, previous_start, previous_start + len(tail), "overlap"))
                    current_len = len(tail) + 2
        current.append((block_text, start, end, kind))
        current_len += block_len + (2 if current_len else 0)
    flush()
    return chunks


def _markdown_blocks(lines: list[tuple[int, str]], body_start: int, body_end: int) -> list[tuple[str, int, int, str]]:
    """Group lines into table, code, list and paragraph blocks with offsets."""
    blocks: list[tuple[str, int, int, str]] = []
    i = 0
    while i < len(lines):
        _, line = lines[i]
        if not line.strip():
            i += 1
            continue
        if FENCE_RE.match(line):
            kind = "code"
            j = i
            while j < len(lines) and not (j > i and FENCE_RE.match(lines[j][1])):
                j += 1
            j = min(j + 1, len(lines))
        elif TABLE_ROW_RE.match(line):
            kind = "table"
            j = i
            while j < len(lines) and (TABLE_ROW_RE.match(lines[j][1]) or lines[j][1].strip()):
                j += 1
        elif LIST_ITEM_RE.match(line):
            kind = "list"
            j = i + 1
            while j < len(lines):
                nxt = lines[j][1]
                if not nxt.strip():
                    if j + 1 < len(lines) and LIST_ITEM_RE.match(lines[j + 1][1]):
                        j += 1
                        continue
                    break
                if LIST_ITEM_RE.match(nxt) or nxt.startswith(("  ", "\t")):
                    j += 1
                    continue
                break
        else:
            kind = "prose"
            j = i + 1
            while j < len(lines) and lines[j][1].strip() and not FENCE_RE.match(lines[j][1]) and not TABLE_ROW_RE.match(lines[j][1]) and not LIST_ITEM_RE.match(lines[j][1]):
                j += 1
        chunk_lines = lines[i:j]
        text = "\n".join(item[1] for item in chunk_lines).strip()
        if text:
            raw_start = chunk_lines[0][0]
            raw_end = chunk_lines[-1][0] + len(chunk_lines[-1][1])
            blocks.append((text, raw_start, raw_end, kind))
        i = j
    return blocks


def chunk_markdown(text: str, max_chars: int, overlap: int) -> list[ChunkDraft]:
    line_offsets: list[tuple[int, str]] = []
    position = 0
    for line in text.split("\n"):
        line_offsets.append((position, line))
        position += len(line) + 1
    sections: list[tuple[list[str], list[tuple[int, str]], int]] = []
    heading_stack: list[tuple[int, str]] = []
    current_path: list[str] = []
    current_lines: list[tuple[int, str]] = []
    current_start = 0
    in_fence = False
    for offset, line in line_offsets:
        if FENCE_RE.match(line):
            in_fence = not in_fence
        match = None if in_fence else HEADING_RE.match(line)
        if match:
            if current_lines or current_path:
                sections.append((list(current_path), current_lines, current_start))
            level = len(match.group(1))
            title = match.group(2).strip()
            heading_stack = [item for item in heading_stack if item[0] < level]
            heading_stack.append((level, title))
            current_path = [item[1] for item in heading_stack]
            current_lines = []
            current_start = offset + len(line) + 1
        else:
            current_lines.append((offset, line))
    if current_lines or current_path:
        sections.append((list(current_path), current_lines, current_start))

    drafts: list[ChunkDraft] = []
    index = 0
    for path, lines, body_start in sections:
        heading_path = " > ".join(path)
        section_title = path[-1] if path else None
        blocks = _markdown_blocks(lines, body_start, len(text))
        if not blocks:
            continue
        packed = _pack_blocks(blocks, max_chars, overlap)
        for content, start, end, kind in packed:
            drafts.append(
                ChunkDraft(
                    chunk_index=index,
                    heading_path=heading_path[:1000],
                    section_title=(section_title[:300] if section_title else None),
                    content=content,
                    char_start=max(0, start),
                    char_end=min(len(text), max(end, start + len(content))),
                    page_number=None,
                    token_count=token_count(content),
                    checksum=_checksum(content),
                    metadata={"kind": kind, "format": "markdown"},
                )
            )
            index += 1
    return drafts


def _is_plain_heading(line: str) -> bool:
    stripped = line.strip()
    if len(stripped) < 4 or len(stripped) > 80:
        return False
    if stripped.endswith((".", ",", ";")):
        return False
    return bool(NUMBERED_HEADING_RE.match(stripped) or CAPS_HEADING_RE.match(stripped))


def chunk_plain(text: str, max_chars: int, overlap: int, page_number: int | None = None, base_offset: int = 0) -> list[ChunkDraft]:
    lines: list[tuple[int, str]] = []
    position = 0
    for line in text.split("\n"):
        lines.append((position, line))
        position += len(line) + 1
    sections: list[tuple[list[str], list[tuple[int, str]], int]] = []
    path: list[str] = []
    current_lines: list[tuple[int, str]] = []
    current_start = 0
    in_fence = False
    for offset, line in lines:
        if FENCE_RE.match(line):
            in_fence = not in_fence
        if not in_fence and _is_plain_heading(line) and any(item[1].strip() for item in current_lines):
            sections.append((list(path), current_lines, current_start))
            path = [line.strip()]
            current_lines = []
            current_start = offset + len(line) + 1
        elif not in_fence and _is_plain_heading(line) and not path:
            path = [line.strip()]
            current_start = offset + len(line) + 1
        else:
            current_lines.append((offset, line))
    if current_lines or path:
        sections.append((list(path), current_lines, current_start))

    drafts: list[ChunkDraft] = []
    index = 0
    for section_path, section_lines, body_start in sections:
        heading_path = " > ".join(section_path)
        section_title = section_path[-1] if section_path else None
        blocks = _markdown_blocks(section_lines, body_start, len(text))
        if not blocks:
            continue
        for content, start, end, kind in _pack_blocks(blocks, max_chars, overlap):
            drafts.append(
                ChunkDraft(
                    chunk_index=index,
                    heading_path=heading_path[:1000],
                    section_title=(section_title[:300] if section_title else None),
                    content=content,
                    char_start=base_offset + max(0, start),
                    char_end=base_offset + min(len(text), max(end, start + len(content))),
                    page_number=page_number,
                    token_count=token_count(content),
                    checksum=_checksum(content),
                    metadata={"kind": kind, "format": "text"},
                )
            )
            index += 1
    return drafts


def chunk_document(
    text: str,
    *,
    fmt: str,
    pages: list[tuple[int, str]] | None = None,
    max_chars: int = 900,
    overlap: int = 120,
) -> list[ChunkDraft]:
    """Chunk a normalized document into indexed drafts with sequential chunk_index."""
    max_chars = max(200, max_chars)
    overlap = max(0, min(overlap, max_chars // 2))
    if fmt == "markdown":
        drafts = chunk_markdown(text, max_chars, overlap)
    elif fmt == "pdf" and pages:
        drafts = []
        offset = 0
        for page_number, page_text in pages:
            page_drafts = chunk_plain(page_text, max_chars, overlap, page_number=page_number, base_offset=offset)
            offset += len(page_text) + 2
            drafts.extend(page_drafts)
    else:
        drafts = chunk_plain(text, max_chars, overlap)
    for index, draft in enumerate(drafts):
        draft.chunk_index = index
    return drafts
