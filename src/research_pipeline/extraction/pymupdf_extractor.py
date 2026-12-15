"""PyMuPDF-based extractor for academic PDFs (text, abstract, sections, page offsets)."""

from __future__ import annotations

import re
import statistics
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from research_pipeline.models import ExtractedDocument, PageText, SectionSpan

_STANDARD_HEADINGS = {
    "abstract",
    "introduction",
    "background",
    "related work",
    "preliminaries",
    "problem formulation",
    "methodology",
    "methods",
    "materials and methods",
    "approach",
    "architecture",
    "model",
    "experiments",
    "experimental setup",
    "evaluation",
    "results",
    "results and discussion",
    "discussion",
    "limitations",
    "conclusion",
    "conclusions",
    "future work",
    "acknowledgements",
    "acknowledgments",
    "references",
    "bibliography",
    "appendix",
}

_NUMBERED_HEADING_RE = re.compile(
    r"^(?:(?:\d+(?:\.\d+){0,3})|(?:[IVX]{1,5}))\.?\s+[A-Z][A-Za-z0-9 ,:\-()/]{2,90}$"
)
_LETTER_HEADING_RE = re.compile(r"^[A-Z]\.\s+[A-Z][A-Za-z0-9 ,:\-()/]{2,80}$")
_ABSTRACT_INLINE_RE = re.compile(
    r"(?:^|\n)\s*(?:abstract|summary)\s*[:.\-—]?\s*\n?(.*?)"
    r"(?=\n\s*(?:keywords|index terms|1\.?\s+introduction|introduction|i\.\s+introduction)\b|\Z)",
    re.IGNORECASE | re.DOTALL,
)
_DEHYPHENATE_RE = re.compile(r"([A-Za-z])-\n([a-z])")


@dataclass(slots=True)
class _RawLine:
    page_number: int
    text: str
    font_size: float
    is_bold: bool
    x0: float
    y0: float
    x1: float
    y1: float


@dataclass(slots=True)
class _RawBlock:
    x0: float
    y0: float
    x1: float
    y1: float
    lines: list[_RawLine]


def _order_blocks_reading_order(blocks: list[_RawBlock], page_width: float) -> list[_RawBlock]:
    """Order blocks in natural reading order, respecting two-column academic layouts."""
    if len(blocks) <= 1 or page_width <= 0:
        return sorted(blocks, key=lambda b: (b.y0, b.x0))

    mid_x = page_width / 2.0
    tol = page_width * 0.04
    left_cols = [b for b in blocks if b.x1 <= mid_x + tol]
    right_cols = [b for b in blocks if b.x0 >= mid_x - tol]

    # Two-column layout heuristic: meaningful content in both halves separated near center.
    if len(left_cols) >= 2 and len(right_cols) >= 2:
        full_width = sorted(
            [b for b in blocks if b not in left_cols and b not in right_cols],
            key=lambda b: (b.y0, b.x0),
        )
        ordered: list[_RawBlock] = []
        col_blocks = [b for b in blocks if b in left_cols or b in right_cols]

        prev_y = float("-inf")
        for band in full_width:
            band_left = sorted(
                [b for b in col_blocks if b in left_cols and prev_y <= b.y0 < band.y0],
                key=lambda b: (b.y0, b.x0),
            )
            band_right = sorted(
                [b for b in col_blocks if b in right_cols and prev_y <= b.y0 < band.y0],
                key=lambda b: (b.y0, b.x0),
            )
            ordered.extend(band_left)
            ordered.extend(band_right)
            ordered.append(band)
            prev_y = band.y1

        tail_left = sorted(
            [b for b in col_blocks if b in left_cols and b.y0 >= prev_y],
            key=lambda b: (b.y0, b.x0),
        )
        tail_right = sorted(
            [b for b in col_blocks if b in right_cols and b.y0 >= prev_y],
            key=lambda b: (b.y0, b.x0),
        )
        ordered.extend(tail_left)
        ordered.extend(tail_right)
        return ordered

    return sorted(blocks, key=lambda b: (b.y0, b.x0))


def _extract_page_lines(page: pymupdf.Page, page_number: int) -> tuple[list[_RawLine], list[str]]:
    """Extract ordered lines and paragraph strings from a single PDF page."""
    raw_dict = page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)
    blocks: list[_RawBlock] = []

    for blk in raw_dict.get("blocks", []):
        if blk.get("type") != 0:
            continue
        bx0, by0, bx1, by1 = blk.get("bbox", (0.0, 0.0, 0.0, 0.0))
        blk_lines: list[_RawLine] = []
        for line in blk.get("lines", []):
            spans = line.get("spans", [])
            if not spans:
                continue
            text_parts: list[str] = []
            weighted_sizes: list[tuple[float, int]] = []
            bold_chars = 0
            total_chars = 0
            for span in spans:
                span_text = span.get("text", "")
                if not span_text.strip():
                    text_parts.append(span_text)
                    continue
                text_parts.append(span_text)
                char_len = len(span_text.strip())
                weighted_sizes.append((float(span.get("size", 10.0)), char_len))
                total_chars += char_len
                if int(span.get("flags", 0)) & 16 or "bold" in str(span.get("font", "")).lower():
                    bold_chars += char_len

            line_text = " ".join("".join(text_parts).split())
            if not line_text:
                continue

            avg_size = (
                sum(sz * cnt for sz, cnt in weighted_sizes) / total_chars
                if total_chars > 0
                else 10.0
            )
            lx0, ly0, lx1, ly1 = line.get("bbox", (bx0, by0, bx1, by1))
            blk_lines.append(
                _RawLine(
                    page_number=page_number,
                    text=line_text,
                    font_size=avg_size,
                    is_bold=(total_chars > 0 and bold_chars / total_chars >= 0.6),
                    x0=float(lx0),
                    y0=float(ly0),
                    x1=float(lx1),
                    y1=float(ly1),
                )
            )
        if blk_lines:
            blocks.append(_RawBlock(float(bx0), float(by0), float(bx1), float(by1), blk_lines))

    ordered_blocks = _order_blocks_reading_order(blocks, float(page.rect.width))
    ordered_lines: list[_RawLine] = []
    paragraphs: list[str] = []
    for blk in ordered_blocks:
        ordered_lines.extend(blk.lines)
        blk_text = "\n".join(line.text for line in blk.lines)
        blk_text = _DEHYPHENATE_RE.sub(r"\1\2", blk_text)
        paragraphs.append(blk_text)

    return ordered_lines, paragraphs


def _heading_level(text: str, font_size: float, body_size: float, is_bold: bool) -> int | None:
    """Detect whether a single line looks like a section heading and return its level."""
    stripped = text.strip().rstrip(":")
    if len(stripped) < 3 or len(stripped) > 100 or stripped.endswith("."):
        return None
    if stripped.isdigit() or "@" in stripped or "http" in stripped.lower():
        return None
    if "\uf0b7" in stripped or "|" in stripped:
        return None

    lowered = stripped.lower()
    if lowered in _STANDARD_HEADINGS:
        return 1

    if _NUMBERED_HEADING_RE.match(stripped):
        prefix = stripped.split(maxsplit=1)[0].rstrip(".")
        if "." in prefix:
            return min(prefix.count(".") + 1, 3)
        return 1

    if _LETTER_HEADING_RE.match(stripped):
        return 2

    # Larger font or multi-word bold standalone title-like phrase (avoid table headers).
    word_count = len(stripped.split())
    if 1 <= word_count <= 9 and not stripped[0].islower():
        if font_size >= body_size * 1.18:
            return 1
        if (
            is_bold
            and word_count >= 2
            and font_size >= body_size * 1.04
            and not any(ch in stripped for ch in ";?!:")
        ):
            return 2

    return None


def _infer_title_from_page_one(lines: list[_RawLine], body_size: float) -> str | None:
    """Infer title from largest text spans near the top of page 1."""
    page_one = [line for line in lines if line.page_number == 1 and len(line.text) > 3]
    if not page_one:
        return None
    max_size = max(line.font_size for line in page_one)
    if max_size < body_size * 1.15:
        return None
    title_lines = [
        line.text
        for line in page_one
        if line.font_size >= max_size * 0.92 and "arxiv:" not in line.text.lower()
    ]
    joined = " ".join(title_lines[:4]).strip()
    return joined if len(joined) >= 6 else None


def _extract_abstract(sections: list[SectionSpan], pages: list[PageText]) -> str | None:
    """Extract abstract from detected Abstract section or page 1 text."""
    for section in sections:
        if section.title.lower().startswith("abstract"):
            cleaned = re.sub(r"^\s*abstract\s*[:.\-—]?\s*", "", section.text, flags=re.IGNORECASE)
            cleaned = " ".join(cleaned.split())
            if len(cleaned) >= 30:
                return cleaned

    first_pages_text = "\n\n".join(p.text for p in pages[:2])
    match = _ABSTRACT_INLINE_RE.search(first_pages_text)
    if match:
        candidate = " ".join(match.group(1).split())
        if len(candidate) >= 30:
            return candidate
    return None


def _page_for_offset(pages: list[PageText], offset: int) -> int:
    for page in pages:
        if page.char_start <= offset <= page.char_end:
            return page.page_number
    return pages[-1].page_number if pages else 1


def _try_ocr_page(page: pymupdf.Page, page_number: int) -> tuple[list[_RawLine], list[str], bool]:
    """Run optional Tesseract OCR via PyMuPDF when a page appears scanned or image-only."""
    try:
        tp = page.get_textpage_ocr(language="eng", dpi=200, full=True)
        raw_text = page.get_text("text", textpage=tp).strip()
    except Exception:
        return [], [], False

    if not raw_text:
        return [], [], False

    paragraphs = [blk.strip() for blk in re.split(r"\n\s*\n", raw_text) if blk.strip()]
    ocr_lines = [
        _RawLine(
            page_number=page_number,
            text=line.strip(),
            font_size=10.0,
            is_bold=False,
            x0=0.0,
            y0=0.0,
            x1=float(page.rect.width),
            y1=float(page.rect.height),
        )
        for line in raw_text.splitlines()
        if line.strip()
    ]
    return ocr_lines, paragraphs, True


def extract_pdf(pdf_path: Path, *, ocr_enabled: bool = True) -> ExtractedDocument:
    """Extract text, abstract, sections, and page information (with optional OCR fallback)."""
    if not pdf_path.is_file():
        raise FileNotFoundError(f"PDF file not found: {pdf_path}")

    with pymupdf.open(pdf_path) as doc:
        page_count = len(doc)
        pdf_meta = dict(doc.metadata or {})
        toc = doc.get_toc(simple=True)

        all_lines: list[_RawLine] = []
        pages: list[PageText] = []
        ocr_pages: list[int] = []
        cursor = 0

        for page_idx in range(page_count):
            page = doc[page_idx]
            page_num = page_idx + 1
            lines, paragraphs = _extract_page_lines(page, page_num)
            page_text = "\n\n".join(paragraphs).strip()
            has_images = bool(page.get_images(full=False))
            is_scanned = len(page_text) < 20 and has_images
            ocr_applied = False

            if len(page_text) < 20 and ocr_enabled and (has_images or len(page_text) == 0):
                ocr_lines, ocr_paras, did_ocr = _try_ocr_page(page, page_num)
                if did_ocr and ocr_paras:
                    lines = ocr_lines
                    paragraphs = ocr_paras
                    page_text = "\n\n".join(paragraphs).strip()
                    is_scanned = True
                    ocr_applied = True
                    ocr_pages.append(page_num)

            all_lines.extend(lines)
            char_start = cursor
            char_end = char_start + len(page_text)
            pages.append(
                PageText(
                    page_number=page_num,
                    text=page_text,
                    char_start=char_start,
                    char_end=char_end,
                    is_scanned=is_scanned,
                    ocr_applied=ocr_applied,
                )
            )
            cursor = char_end + 2  # Account for "\n\n" page separator

    full_text = "\n\n".join(p.text for p in pages)
    font_sizes = [line.font_size for line in all_lines if len(line.text) >= 12]
    body_size = statistics.median(font_sizes) if font_sizes else 10.0

    # Build section boundaries from font/pattern headings across full text.
    heading_candidates: list[tuple[int, str, int]] = []
    # Map each line cleanly onto its position in full_text sequentially.
    search_pos = 0
    for line in all_lines:
        if line.page_number == 1 and line.font_size >= body_size * 1.45:
            # Skip paper title lines from being treated as body sections.
            idx = full_text.find(line.text, search_pos)
            if idx != -1:
                search_pos = idx + len(line.text)
            continue

        lvl = _heading_level(line.text, line.font_size, body_size, line.is_bold)
        idx = full_text.find(line.text, search_pos)
        if idx == -1:
            continue
        search_pos = idx + len(line.text)
        if lvl is not None:
            heading_candidates.append((idx, line.text.strip().rstrip(":"), lvl))

    # Deduplicate consecutive identical or empty spans and build SectionSpans.
    sections: list[SectionSpan] = []
    if heading_candidates:
        first_idx = heading_candidates[0][0]
        if first_idx > 40:
            preamble_text = full_text[:first_idx].strip()
            if preamble_text:
                sections.append(
                    SectionSpan(
                        title="Front Matter",
                        level=1,
                        page_start=1,
                        page_end=_page_for_offset(pages, first_idx - 1),
                        char_start=0,
                        char_end=first_idx,
                        text=preamble_text,
                    )
                )

        for i, (start_idx, heading_title, level) in enumerate(heading_candidates):
            end_idx = heading_candidates[i + 1][0] if i + 1 < len(heading_candidates) else len(full_text)
            sec_text = full_text[start_idx:end_idx].strip()
            if not sec_text:
                continue
            sections.append(
                SectionSpan(
                    title=heading_title,
                    level=level,
                    page_start=_page_for_offset(pages, start_idx),
                    page_end=_page_for_offset(pages, max(start_idx, end_idx - 1)),
                    char_start=start_idx,
                    char_end=end_idx,
                    text=sec_text,
                )
            )
    elif toc:
        # Fallback to embedded PDF outline if no visual headings were found.
        page_map = {p.page_number: p for p in pages}
        for idx_toc, (lvl, title, page_num) in enumerate(toc):
            start_page = max(1, min(page_num, page_count or 1))
            next_page = (
                max(start_page, min(toc[idx_toc + 1][2], page_count or 1))
                if idx_toc + 1 < len(toc)
                else (page_count or 1)
            )
            c_start = page_map[start_page].char_start if start_page in page_map else 0
            c_end = page_map[next_page].char_end if next_page in page_map else len(full_text)
            sections.append(
                SectionSpan(
                    title=title.strip() or f"Section {idx_toc + 1}",
                    level=int(lvl),
                    page_start=start_page,
                    page_end=next_page,
                    char_start=c_start,
                    char_end=c_end,
                    text=full_text[c_start:c_end].strip(),
                )
            )

    if not sections and full_text.strip():
        sections.append(
            SectionSpan(
                title="Body",
                level=1,
                page_start=1,
                page_end=max(1, page_count),
                char_start=0,
                char_end=len(full_text),
                text=full_text.strip(),
            )
        )

    raw_title = str(pdf_meta.get("title") or "").strip()
    if not raw_title or raw_title.lower() in {"untitled", "unknown", "document"}:
        inferred_title = _infer_title_from_page_one(all_lines, body_size)
    else:
        inferred_title = raw_title

    raw_author = str(pdf_meta.get("author") or "").strip()
    authors = [
        name.strip()
        for name in re.split(r"[;,]", raw_author)
        if name.strip()
    ]

    abstract = _extract_abstract(sections, pages)

    return ExtractedDocument(
        title=inferred_title,
        authors=authors,
        abstract=abstract,
        page_count=page_count,
        pages=pages,
        sections=sections,
        full_text=full_text,
        pdf_metadata=pdf_meta,
        ocr_pages=ocr_pages,
    )
