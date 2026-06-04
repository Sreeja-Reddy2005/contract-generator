"""Generic DOCX/PDF parsing - format-agnostic clause extraction."""

import re
from pathlib import Path
from typing import Any

from docx import Document as DocxDocument
from pypdf import PdfReader

from app.core.logging_config import get_logger
from app.services.placeholder_engine import detect_placeholders

logger = get_logger(__name__)

SECTION_PATTERNS = [
    re.compile(r"^(?:\d+\.|\d+\.\d+\.)\s+(.+)$"),
    re.compile(r"^(?:ARTICLE|SECTION|CLAUSE)\s+[IVX\d]+[\.:\s]+(.+)$", re.I),
    re.compile(r"^OPTIONAL\s+SCHEDULE\s+[A-Z]\b.*$", re.I),
    re.compile(r"^SCHEDULE\s+[A-Z]\b.*$", re.I),
    re.compile(r"^IN\s+WITNESS\b.*$", re.I),
    re.compile(r"^([A-Z][A-Z\s]{3,50})$"),
]


def extract_text_from_file(file_path: Path) -> str:
    suffix = file_path.suffix.lower()
    if suffix == ".docx":
        return _extract_docx(file_path)
    if suffix == ".pdf":
        return _extract_pdf(file_path)
    if suffix in ("", ".txt", ".md"):
        return file_path.read_text(encoding="utf-8", errors="replace")
    raise ValueError(f"Unsupported file format: {suffix}")


def _extract_docx(file_path: Path) -> str:
    doc = DocxDocument(str(file_path))
    paragraphs: list[str] = []
    for para in doc.paragraphs:
        text = para.text.strip()
        if text:
            paragraphs.append(text)
    for table in doc.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if cells:
                paragraphs.append(" | ".join(cells))
    return "\n\n".join(paragraphs)


def _extract_pdf(file_path: Path) -> str:
    reader = PdfReader(str(file_path))
    pages: list[str] = []
    for page in reader.pages:
        text = page.extract_text()
        if text:
            pages.append(text.strip())
    return "\n\n".join(pages)


def _is_section_header(line: str) -> bool:
    stripped = line.strip()
    if len(stripped) < 3 or len(stripped) > 120:
        return False
    for pattern in SECTION_PATTERNS:
        if pattern.match(stripped):
            return True
    return False


def extract_clauses(text: str, metadata: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """
    Split document into clauses using structural heuristics.
    No hardcoded section names - uses numbering/headers/blank lines.
    """
    metadata = metadata or {}
    min_clause_length = metadata.get("min_clause_length", 50)
    split_on_double_newline = metadata.get("split_on_paragraphs", True)

    lines = text.split("\n")
    clauses: list[dict[str, Any]] = []
    current_title: str | None = None
    current_lines: list[str] = []

    def flush_clause() -> None:
        nonlocal current_title, current_lines
        content = "\n".join(current_lines).strip()
        if len(content) >= min_clause_length:
            placeholders = detect_placeholders(content)
            clauses.append({
                "section_title": current_title,
                "content": content,
                "placeholders": placeholders,
                "order_index": len(clauses),
            })
        current_lines = []

    for line in lines:
        stripped = line.strip()
        if not stripped:
            if split_on_double_newline and current_lines:
                flush_clause()
            continue
        if _is_section_header(stripped):
            flush_clause()
            current_title = stripped
            continue
        current_lines.append(stripped)

    flush_clause()

    if not clauses and text.strip():
        placeholders = detect_placeholders(text)
        clauses.append({
            "section_title": metadata.get("default_section_title"),
            "content": text.strip(),
            "placeholders": placeholders,
            "order_index": 0,
        })

    return clauses
