"""File validation and text extraction for PDF, Markdown and plain text."""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from pathlib import Path

from app.core.config import Settings, get_settings
from app.core.exceptions import BadRequestError
from app.knowledge.text import detect_language, normalize_text

ALLOWED_EXTENSIONS = {".md", ".markdown", ".txt", ".pdf"}
MARKDOWN_EXTENSIONS = {".md", ".markdown"}

ALLOWED_MIME_TYPES = {
    ".pdf": {"application/pdf"},
    ".md": {"text/markdown", "text/x-markdown", "text/plain", "text/md"},
    ".markdown": {"text/markdown", "text/x-markdown", "text/plain", "text/md"},
    ".txt": {"text/plain"},
}
GENERIC_MIME = {"", "application/octet-stream", "binary/octet-stream"}

CONTROL_RATIO_LIMIT = 0.02
MIN_EXTRACTED_CHARS = 20


class DocumentValidationError(BadRequestError):
    code = "document_validation_error"


@dataclass
class ExtractedDocument:
    text: str
    mime_type: str
    source_filename: str | None
    format: str
    pages: list[tuple[int, str]] | None = None
    page_count: int | None = None
    language: str = "unknown"
    warnings: list[str] = field(default_factory=list)


def validate_size(size: int, settings: Settings) -> None:
    if size <= 0:
        raise DocumentValidationError("The document is empty.")
    if size > settings.knowledge_max_upload_bytes:
        limit_mb = settings.knowledge_max_upload_bytes / (1024 * 1024)
        raise DocumentValidationError(
            f"The document is {size / (1024 * 1024):.1f} MB, above the {limit_mb:g} MB limit.",
            details={"max_bytes": settings.knowledge_max_upload_bytes, "size_bytes": size},
        )


def _validate_text_bytes(data: bytes) -> str:
    if b"\x00" in data:
        raise DocumentValidationError("Binary content is not accepted for text documents.")
    lower = data[:4096]
    if lower.lstrip().startswith(b"%PDF-"):
        raise DocumentValidationError("This file has PDF content but a text extension.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    sample = text[:8192]
    if sample:
        control = sum(1 for ch in sample if ord(ch) < 32 and ch not in "\n\r\t")
        if control / len(sample) > CONTROL_RATIO_LIMIT:
            raise DocumentValidationError("The file looks binary, not like plain text or Markdown.")
    return text


def _extract_pdf(data: bytes, settings: Settings) -> tuple[list[tuple[int, str]], int]:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
    except PdfReadError as exc:
        raise DocumentValidationError(f"The PDF could not be read: {exc}") from exc
    except Exception as exc:  # noqa: BLE001 - malformed files must fail cleanly
        raise DocumentValidationError("The PDF could not be read.") from exc
    if reader.is_encrypted:
        raise DocumentValidationError("Encrypted PDFs are not supported. Upload an unprotected copy.")
    page_count = len(reader.pages)
    if page_count == 0:
        raise DocumentValidationError("The PDF has no pages.")
    if page_count > settings.knowledge_max_pdf_pages:
        raise DocumentValidationError(
            f"The PDF has {page_count} pages, above the {settings.knowledge_max_pdf_pages} page limit.",
            details={"page_count": page_count, "max_pages": settings.knowledge_max_pdf_pages},
        )
    pages: list[tuple[int, str]] = []
    for index, page in enumerate(reader.pages, start=1):
        try:
            raw = page.extract_text() or ""
        except Exception:  # noqa: BLE001 - one unreadable page should not hide the rest
            raw = ""
        text = normalize_text(raw)
        if text:
            pages.append((index, text))
    return pages, page_count


def extract_document(
    data: bytes,
    filename: str | None,
    declared_mime: str | None,
    *,
    settings: Settings | None = None,
) -> ExtractedDocument:
    """Validate and extract a file upload into normalised plain text."""
    settings = settings or get_settings()
    validate_size(len(data), settings)
    if not filename:
        raise DocumentValidationError("A filename with a .md, .txt or .pdf extension is required.")
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise DocumentValidationError(
            f"Unsupported file type '{ext or 'none'}'. Allowed: .md, .markdown, .txt, .pdf.",
            details={"allowed_extensions": sorted(ALLOWED_EXTENSIONS)},
        )
    mime = (declared_mime or "").split(";")[0].strip().lower()
    if mime not in GENERIC_MIME and mime not in ALLOWED_MIME_TYPES[ext]:
        raise DocumentValidationError(
            f"The declared content type '{mime}' does not match the file extension '{ext}'.",
            details={"declared_mime": mime, "allowed_mime_types": sorted(ALLOWED_MIME_TYPES[ext])},
        )
    warnings: list[str] = []
    if ext == ".pdf":
        if not data.lstrip()[:5].startswith(b"%PDF-"):
            raise DocumentValidationError("The file does not start with a PDF signature.")
        pages, page_count = _extract_pdf(data, settings)
        text = "\n\n".join(page_text for _, page_text in pages)
        if len(text.strip()) < MIN_EXTRACTED_CHARS:
            raise DocumentValidationError(
                "No extractable text was found in the PDF (it may be scanned images). "
                "Upload a text-based PDF or paste the content."
            )
        language = detect_language(text)
        return ExtractedDocument(
            text=text,
            mime_type="application/pdf",
            source_filename=Path(filename).name,
            format="pdf",
            pages=pages,
            page_count=page_count,
            language=language,
            warnings=warnings,
        )
    if data.lstrip()[:5].startswith(b"%PDF-"):
        raise DocumentValidationError("This file has PDF content but a text extension.")
    raw = _validate_text_bytes(data)
    text = normalize_text(raw)
    if len(text.strip()) < MIN_EXTRACTED_CHARS:
        raise DocumentValidationError("The document has too little text to index (minimum 20 characters).")
    if re.search(r"<(script|style)\b", raw, re.IGNORECASE):
        warnings.append("Embedded scripts or styles were stripped before indexing.")
    fmt = "markdown" if ext in MARKDOWN_EXTENSIONS else "text"
    return ExtractedDocument(
        text=text,
        mime_type="text/markdown" if fmt == "markdown" else "text/plain",
        source_filename=Path(filename).name,
        format=fmt,
        language=detect_language(text),
        warnings=warnings,
    )


def extract_pasted_text(text: str, *, settings: Settings | None = None, title: str | None = None) -> ExtractedDocument:
    settings = settings or get_settings()
    if not isinstance(text, str):
        raise DocumentValidationError("Pasted content must be text.")
    data = text.encode("utf-8")
    validate_size(len(data), settings)
    normalized = normalize_text(text)
    if len(normalized) < MIN_EXTRACTED_CHARS:
        raise DocumentValidationError("The pasted text is too short to index (minimum 20 characters).")
    name = (title or "pasted-note").strip()[:80] or "pasted-note"
    fmt = "markdown" if re.search(r"^#{1,6}\s+\S", normalized, re.MULTILINE) else "text"
    return ExtractedDocument(
        text=normalized,
        mime_type="text/markdown" if fmt == "markdown" else "text/plain",
        source_filename=f"{name}.{'md' if fmt == 'markdown' else 'txt'}",
        format=fmt,
        language=detect_language(normalized),
    )
