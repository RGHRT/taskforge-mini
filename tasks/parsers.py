import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

import pymupdf

from .exceptions import PermanentProcessingError
from .models import DocumentTask


class DocumentParseError(PermanentProcessingError):
    """Raised when an uploaded document cannot be read or parsed."""


@dataclass(frozen=True)
class ParsedDocument:
    page_count: int
    text: str
    warning: str = ""


class DocumentStatistics(TypedDict):
    page_count: int
    character_count: int
    word_count: int
    keywords: list[dict[str, int | str]]
    text_preview: str
    full_text: str


def parse_txt(file_path: str | Path) -> ParsedDocument:
    path = Path(file_path)
    try:
        content = path.read_bytes()
    except OSError as exc:
        raise DocumentParseError("The TXT file could not be read.") from exc

    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return ParsedDocument(page_count=1, text=content.decode(encoding))
        except UnicodeDecodeError:
            continue

    raise DocumentParseError(
        "The TXT file could not be decoded as utf-8-sig, utf-8, or gb18030."
    )


def parse_pdf(file_path: str | Path) -> ParsedDocument:
    try:
        with pymupdf.open(str(file_path)) as document:
            page_count = document.page_count
            text = "".join(page.get_text() for page in document)
    except Exception as exc:
        raise DocumentParseError("The PDF file is damaged or unreadable.") from exc

    warning = "The PDF contains no extractable text; OCR is not enabled." if not text.strip() else ""
    return ParsedDocument(page_count=page_count, text=text, warning=warning)


def parse_document(task: DocumentTask) -> ParsedDocument:
    try:
        file_path = task.file.path
    except (NotImplementedError, ValueError) as exc:
        raise DocumentParseError("The stored document path is unavailable.") from exc

    if task.file_type == "txt":
        return parse_txt(file_path)
    if task.file_type == "pdf":
        return parse_pdf(file_path)
    raise DocumentParseError(f"Unsupported stored file type: {task.file_type}")


def build_document_statistics(parsed: ParsedDocument) -> DocumentStatistics:
    tokens = re.findall(r"[A-Za-z0-9']+|[\u4e00-\u9fff]", parsed.text.lower())
    keyword_counts = Counter(tokens).most_common(10)
    keywords: list[dict[str, int | str]] = [
        {"word": word, "count": count}
        for word, count in keyword_counts
    ]
    return {
        "page_count": parsed.page_count,
        "character_count": len(parsed.text),
        "word_count": len(tokens),
        "keywords": keywords,
        "text_preview": parsed.text[:1000],
        "full_text": parsed.text,
    }
