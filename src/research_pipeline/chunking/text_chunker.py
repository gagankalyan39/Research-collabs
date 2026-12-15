"""Section-aware, page-tracked overlapping passage chunker."""

from __future__ import annotations

import re
from dataclasses import dataclass

from research_pipeline.models import ExtractedDocument, PageText, PassageChunk, SectionSpan

_TOKEN_RE = re.compile(r"\w+|[^\w\s]")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(\[\"'])")


@dataclass(slots=True)
class _TextUnit:
    text: str
    char_start: int
    char_end: int
    tokens: int


def estimate_token_count(text: str) -> int:
    """Estimate token count for sizing chunks safely within BGE-small's 512-token window."""
    return len(_TOKEN_RE.findall(text))


def _page_range_for_span(pages: list[PageText], char_start: int, char_end: int) -> tuple[int, int]:
    if not pages:
        return (1, 1)
    start_page = pages[0].page_number
    end_page = pages[-1].page_number
    for page in pages:
        if page.char_start <= char_start <= page.char_end:
            start_page = page.page_number
            break
    for page in pages:
        if page.char_start <= max(char_start, char_end - 1) <= page.char_end:
            end_page = page.page_number
            break
    return (start_page, max(start_page, end_page))


def _split_long_unit(text: str, base_offset: int, max_tokens: int) -> list[_TextUnit]:
    """Split an oversized paragraph/sentence into word-aligned sub-units."""
    words = list(re.finditer(r"\S+", text))
    if not words:
        return []

    units: list[_TextUnit] = []
    start_word = 0
    while start_word < len(words):
        end_word = min(len(words), start_word + max_tokens)
        # Shrink window until estimated token count fits max_tokens.
        while end_word > start_word + 1:
            slice_text = text[words[start_word].start() : words[end_word - 1].end()]
            if estimate_token_count(slice_text) <= max_tokens:
                break
            end_word -= max(1, (end_word - start_word) // 4)

        seg_start = words[start_word].start()
        seg_end = words[end_word - 1].end()
        seg_text = text[seg_start:seg_end].strip()
        if seg_text:
            units.append(
                _TextUnit(
                    text=seg_text,
                    char_start=base_offset + seg_start,
                    char_end=base_offset + seg_end,
                    tokens=estimate_token_count(seg_text),
                )
            )
        start_word = end_word
    return units


def _split_section_to_units(section: SectionSpan, max_tokens: int) -> list[_TextUnit]:
    """Break a section into paragraph/sentence units keeping accurate global offsets."""
    units: list[_TextUnit] = []
    raw_text = section.text
    if not raw_text.strip():
        return units

    for para_match in re.finditer(r"(?:[^\n]|\n(?!\s*\n))+", raw_text):
        para_raw = para_match.group(0)
        para_stripped = para_raw.strip()
        if not para_stripped:
            continue
        leading_ws = len(para_raw) - len(para_raw.lstrip())
        para_base = section.char_start + para_match.start() + leading_ws

        # Break paragraph into sentences while preserving offsets.
        sent_cursor = 0
        parts = _SENTENCE_SPLIT_RE.split(para_stripped)
        for part in parts:
            part_clean = part.strip()
            if not part_clean:
                continue
            found_at = para_stripped.find(part_clean, sent_cursor)
            if found_at == -1:
                found_at = sent_cursor
            sent_cursor = found_at + len(part_clean)
            tok_count = estimate_token_count(part_clean)
            if tok_count > max_tokens:
                units.extend(_split_long_unit(part_clean, para_base + found_at, max_tokens))
            else:
                units.append(
                    _TextUnit(
                        text=part_clean,
                        char_start=para_base + found_at,
                        char_end=para_base + found_at + len(part_clean),
                        tokens=tok_count,
                    )
                )
    return units


def _merge_short_sections(
    sections: list[SectionSpan],
    min_tokens: int,
) -> list[SectionSpan]:
    """Merge tiny heading-only or stub sections with neighbors to avoid noise embeddings."""
    if len(sections) <= 1:
        return sections

    merged: list[SectionSpan] = []
    pending_text_parts: list[str] = []
    pending_start: int | None = None
    pending_page_start: int | None = None
    pending_title: str | None = None
    pending_level: int = 1

    for sec in sections:
        if pending_start is None:
            pending_start = sec.char_start
            pending_page_start = sec.page_start
            pending_title = sec.title
            pending_level = sec.level

        pending_text_parts.append(sec.text)
        combined = "\n\n".join(pending_text_parts).strip()

        # Prefer the first substantive non-stub section title if a tiny stub preceded it.
        if pending_title in {"Front Matter", "Report metadata"} or estimate_token_count(sec.text) >= min_tokens:
            if estimate_token_count(sec.text) >= min_tokens:
                pending_title = sec.title
                pending_level = sec.level

        if estimate_token_count(combined) >= min_tokens:
            merged.append(
                SectionSpan(
                    title=pending_title or sec.title,
                    level=pending_level,
                    page_start=pending_page_start or sec.page_start,
                    page_end=sec.page_end,
                    char_start=pending_start,
                    char_end=sec.char_end,
                    text=combined,
                )
            )
            pending_text_parts = []
            pending_start = None
            pending_page_start = None
            pending_title = None

    if pending_text_parts and pending_start is not None:
        leftover = "\n\n".join(pending_text_parts).strip()
        if merged:
            prev = merged[-1]
            merged[-1] = SectionSpan(
                title=prev.title,
                level=prev.level,
                page_start=prev.page_start,
                page_end=sections[-1].page_end,
                char_start=prev.char_start,
                char_end=sections[-1].char_end,
                text=f"{prev.text}\n\n{leftover}".strip(),
            )
        else:
            merged.append(
                SectionSpan(
                    title=pending_title or sections[0].title,
                    level=pending_level,
                    page_start=pending_page_start or sections[0].page_start,
                    page_end=sections[-1].page_end,
                    char_start=pending_start,
                    char_end=sections[-1].char_end,
                    text=leftover,
                )
            )

    return merged


def chunk_document(
    document: ExtractedDocument,
    *,
    chunk_size_tokens: int = 380,
    chunk_overlap_tokens: int = 64,
    min_chunk_tokens: int = 45,
) -> list[PassageChunk]:
    """Split an extracted document into smaller overlapping passages with provenance."""
    if chunk_overlap_tokens >= chunk_size_tokens:
        raise ValueError("`chunk_overlap_tokens` must be smaller than `chunk_size_tokens`.")

    sections = list(document.sections)
    if not sections and document.full_text.strip():
        sections = [
            SectionSpan(
                title="Body",
                level=1,
                page_start=1,
                page_end=max(1, document.page_count),
                char_start=0,
                char_end=len(document.full_text),
                text=document.full_text,
            )
        ]

    sections = _merge_short_sections(sections, min_tokens=min_chunk_tokens)

    chunks: list[PassageChunk] = []
    chunk_index = 0

    for section in sections:
        units = _split_section_to_units(section, max_tokens=chunk_size_tokens)
        if not units:
            continue

        window: list[_TextUnit] = []
        window_tokens = 0
        emitted_last_end = -1
        section_first_chunk_idx = len(chunks)

        def _flush(current_window: list[_TextUnit], is_tail: bool) -> None:
            nonlocal chunk_index, emitted_last_end
            if not current_window:
                return
            joined_text = " ".join(u.text for u in current_window).strip()
            tok_count = estimate_token_count(joined_text)
            c_start = current_window[0].char_start
            c_end = current_window[-1].char_end

            # Avoid emitting a tiny tail chunk that adds nothing beyond prior overlap.
            if is_tail and tok_count < min_chunk_tokens and c_end <= emitted_last_end:
                return

            # Merge tiny trailing section fragment into previous chunk of same section when safe.
            if (
                is_tail
                and tok_count < min_chunk_tokens
                and len(chunks) > section_first_chunk_idx
                and chunks[-1].token_count + tok_count <= 450
            ):
                prev = chunks[-1]
                # Only append units beyond previous chunk end to avoid repeating overlap.
                extra_units = [u for u in current_window if u.char_end > prev.char_end]
                if extra_units:
                    extra_text = " ".join(u.text for u in extra_units).strip()
                    combined_text = f"{prev.text} {extra_text}".strip()
                    prev.text = combined_text
                    prev.char_end = extra_units[-1].char_end
                    prev.page_end = max(
                        prev.page_end,
                        _page_range_for_span(document.pages, prev.char_start, prev.char_end)[1],
                    )
                    prev.token_count = estimate_token_count(combined_text)
                    emitted_last_end = max(emitted_last_end, prev.char_end)
                return

            p_start, p_end = _page_range_for_span(document.pages, c_start, c_end)
            chunks.append(
                PassageChunk(
                    chunk_index=chunk_index,
                    section_title=section.title,
                    page_start=p_start,
                    page_end=p_end,
                    char_start=c_start,
                    char_end=c_end,
                    token_count=tok_count,
                    text=joined_text,
                    metadata={"section_level": section.level},
                )
            )
            chunk_index += 1
            emitted_last_end = max(emitted_last_end, c_end)

        for unit in units:
            projected = window_tokens + unit.tokens + (1 if window else 0)
            if window and projected > chunk_size_tokens:
                _flush(window, is_tail=False)
                # Retain trailing units up to chunk_overlap_tokens.
                overlap: list[_TextUnit] = []
                overlap_tokens = 0
                for prev in reversed(window):
                    if overlap_tokens + prev.tokens > chunk_overlap_tokens and overlap:
                        break
                    if prev.tokens <= chunk_overlap_tokens:
                        overlap.insert(0, prev)
                        overlap_tokens += prev.tokens
                    else:
                        break
                window = overlap
                window_tokens = sum(u.tokens for u in window)

            window.append(unit)
            window_tokens += unit.tokens

        if window:
            _flush(window, is_tail=True)

    return chunks
