"""Text from an uploaded or stored document (PDF, DOCX or plain text), with a typed failure reason.

PDF reading reuses app.parsing.pdf_parser (two-column aware). DOCX uses python-docx (paragraphs and tables).
"""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass

from app.parsing.pdf_parser import PDFParseError, extract_text as extract_pdf_text


class DocumentError(ValueError):
    """kind: password_protected | unsupported | failed"""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


@dataclass
class DocumentText:
    text: str
    kind: str  # pdf | docx | text
    pages: int = 0


def _docx_text(data: bytes) -> str:
    from docx import Document  # python-docx; imported lazily so the app starts without it

    doc = Document(io.BytesIO(data))
    parts = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                parts.append(" | ".join(dict.fromkeys(cells)))  # merged cells repeat; keep one copy
    return "\n".join(parts)


def is_docx(data: bytes) -> bool:
    if not data.startswith(b"PK"):
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return "word/document.xml" in z.namelist()
    except zipfile.BadZipFile:
        return False


def document_text(data: bytes, filename: str | None = None, allow_plain_text: bool = True) -> DocumentText:
    """Extract text or raise DocumentError with the reason (never returns empty text)."""
    name = (filename or "").lower()
    if data.startswith(b"%PDF"):
        try:
            parsed = extract_pdf_text(data)
        except PDFParseError as exc:
            msg = str(exc)
            raise DocumentError("password_protected" if "password" in msg.lower() else "failed", msg) from exc
        return DocumentText(parsed.text, "pdf", getattr(parsed, "pages", 0) or 0)
    if is_docx(data):
        try:
            text = _docx_text(data)
        except Exception as exc:  # noqa: BLE001 - python-docx raises several unrelated types on bad files
            raise DocumentError("failed", f"Cannot read DOCX: {exc}") from exc
        if not text.strip():
            raise DocumentError("failed", "The DOCX file has no text")
        return DocumentText(text, "docx")
    if data.startswith(b"\xd0\xcf\x11\xe0") or name.endswith(".doc"):
        raise DocumentError("unsupported", "Old Word .doc files are not supported; save as PDF or DOCX")
    if allow_plain_text and (name.endswith((".txt", ".md")) or not name):
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("latin-1", errors="replace")
        if text.strip():
            return DocumentText(text, "text")
    raise DocumentError("unsupported", "Unsupported file type; use PDF or DOCX")
