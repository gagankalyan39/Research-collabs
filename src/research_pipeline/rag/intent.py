"""Deterministic + context-aware intent detection for the Chanakya AI Research Assistant."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Literal, Sequence

IntentKind = Literal[
    "greeting",
    "general_question",
    "general_explanation",
    "pdf_summary",
    "pdf_question",
    "specific_term",
    "page_question",
    "section_question",
    "document_comparison",
    "question_generation",
    "excerpt_explanation",
    "follow_up",
    "unclear",
]

_TYPO_FIXES: dict[str, str] = {
    "explzin": "explain",
    "explan": "explain",
    "explian": "explain",
    "expln": "explain",
    "sumarize": "summarize",
    "summarze": "summarize",
    "summarze": "summarize",
    "summery": "summary",
    "metodology": "methodology",
    "methodolgy": "methodology",
    "limtations": "limitations",
    "limitatons": "limitations",
    "questoins": "questions",
    "qustions": "questions",
    "questons": "questions",
    "compar": "compare",
}
_TYPO_RE = re.compile(
    r"\b(" + "|".join(re.escape(k) for k in _TYPO_FIXES) + r")\b",
    re.IGNORECASE,
)


def _normalize_query_typos(text: str) -> str:
    return _TYPO_RE.sub(lambda m: _TYPO_FIXES[m.group(1).lower()], text)


def _clean_search_text(text: str) -> str:
    no_cites = re.sub(r"\[S\d+\]", " ", text)
    return " ".join(_normalize_query_typos(no_cites).split()).strip()

_GREETING_RE = re.compile(
    r"^\s*(?:hi+|hello+|hey+|hii+|greetings|good\s+(?:morning|afternoon|evening)|"
    r"who\s+are\s+you|what\s+can\s+you\s+do|help\s+me\s+get\s+started)\b[!?. \t]*$",
    re.IGNORECASE,
)

_PAGE_RE = re.compile(r"\b(?:page|pages|pg|p\.)\s*(\d{1,4})(?:\s*(?:-|to|and)\s*(\d{1,4}))?\b", re.IGNORECASE)

_SECTION_MAP: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("abstract", ("abstract",)),
    ("introduction", ("introduction", "background")),
    ("methodology", ("methodology", "method", "methods", "approach", "architecture", "experimental setup", "proposed model", "framework")),
    ("dataset", ("dataset", "datasets", "corpus", "data collection", "benchmark", "benchmarks", "training data")),
    ("results", ("result", "results", "findings", "evaluation", "experiment", "experiments", "performance", "metrics")),
    ("limitations", ("limitation", "limitations", "weakness", "drawback", "shortcoming")),
    ("conclusion", ("conclusion", "conclusions", "takeaway", "takeaways")),
    ("future work", ("future work", "future research", "future direction", "future directions", "next steps")),
    ("contributions", ("contribution", "contributions", "novelty")),
    ("objectives", ("objective", "objectives", "research question", "research problem", "goal", "goals")),
    ("references", ("reference", "references", "bibliography")),
)

_DOC_REF_RE = re.compile(
    r"\b(?:this\s+(?:pdf|paper|document|article|study|work|research)|"
    r"the\s+(?:pdf|paper|document|authors|researchers)|"
    r"uploaded\s+(?:pdf|paper|document)|above\s+paper|selected\s+(?:pdf|paper))\b",
    re.IGNORECASE,
)

_COMPARE_RE = re.compile(r"\b(?:compare|comparison|contrast|versus|vs\.?|difference\s+between)\b", re.IGNORECASE)

_FULL_SUMMARY_RE = re.compile(
    r"\b(?:summarize\s+(?:the\s+)?(?:entire|whole|full)\s+(?:pdf|paper|document)|"
    r"full\s+(?:pdf|paper|document)\s+summary|"
    r"(?:summarize|explain)\s+(?:me\s+)?this(?:\s+(?:pdf|paper|research\s+paper|document))?\s*[.?!]*$|"
    r"explain\s+this\s+(?:pdf|paper|research\s+paper|document)|"
    r"overview\s+of\s+(?:this|the)\s+(?:pdf|paper|document)|"
    r"what\s+(?:is|are)\s+(?:this|the)\s+(?:pdf|paper|document|article|study|work)\s+about|"
    r"what\s+is\s+this\s+about|"
    r"what\s+does\s+(?:this|the)\s+(?:pdf|paper|document)\s+(?:cover|say|do|discuss)|"
    r"tell\s+me\s+about\s+(?:this|the)\s+(?:pdf|paper|document)|"
    r"main\s+findings)\b",
    re.IGNORECASE,
)

_QUESTION_GEN_RE = re.compile(
    r"\b(?:(?:generate|create|make|write|suggest|give\s+me|list|prepare)\s+(?:\w+\s+){0,3}"
    r"(?:questions|viva\s+questions|quiz|mcqs|test\s+questions|research\s+questions|interview\s+questions)"
    r"|quiz\s+me)\b",
    re.IGNORECASE,
)

_EXCERPT_PROMPT_RE = re.compile(
    r"\b(?:explain|break\s+down|unpack|clarify|interpret)\s+(?:this\s+)?(?:particular\s+)?(?:excerpt|snippet|quote|paragraph|passage|line|text)\b",
    re.IGNORECASE,
)

_TERM_QUERY_RE = re.compile(
    r"^\s*(?:what\s+(?:is|are)\s+(?:a|an|the)?\s*([^?.,!]{2,80})|"
    r"define\s+([^?.,!]{2,80})|"
    r"meaning\s+of\s+([^?.,!]{2,80})|"
    r"explain\s+(?:the\s+)?(?:concept|term)\s+([^?.,!]{2,80}))\s*[?.!]*\s*$",
    re.IGNORECASE,
)

_EXPLAIN_CONCEPT_RE = re.compile(
    r"^\s*explain\s+(?!this\s+(?:pdf|paper|document|page|section|paragraph|particular|concept)\b)"
    r"(?!(?:the\s+)?(?:methodology|methods|dataset|datasets|limitations|results|abstract|conclusion|introduction)\b)"
    r"([A-Za-z0-9 \-_/]{2,70})[.?!]*\s*$",
    re.IGNORECASE,
)

_NON_TERM_REFERENTIALS = {
    "this", "that", "it", "its", "they", "them", "this about", "that about",
    "this concept", "that concept", "concept", "the concept", "this paper",
    "the paper", "this pdf", "the pdf", "this document", "the document",
    "this section", "the section", "this paragraph", "this particular paragraph",
    "the methodology", "methodology", "its methodology", "their methodology",
    "its limitations", "limitations", "the limitations", "dataset", "the dataset",
    "results", "the results", "abstract", "conclusion", "future work",
    "contributions", "objectives",
}

_FOLLOWUP_RE = re.compile(
    r"\b(?:it|its|they|their|them|that|this|those|these)\b|"
    r"^\s*(?:give\s+me\s+(?:an\s+)?example|another\s+example|elaborate|go\s+deeper|"
    r"explain\s+(?:more|simply|simpler)|why\??|how\s+so\??|what\s+about\s+)",
    re.IGNORECASE,
)

_LIBRARY_CUE_RE = re.compile(
    r"\b(?:in\s+(?:our|the|my)\s+library|from\s+the\s+papers|cite|citations|with\s+sources)\b",
    re.IGNORECASE,
)


@dataclass(slots=True)
class IntentDecision:
    """Routing decision produced before retrieval or LLM generation."""

    intent: IntentKind
    use_rag: bool
    search_query: str
    page_numbers: list[int] = field(default_factory=list)
    section_hints: list[str] = field(default_factory=list)
    term_target: str | None = None
    needs_pdf_selection: bool = False
    resolved_from_followup: bool = False
    reason: str = ""


def _extract_section_hints(text: str) -> list[str]:
    lowered = text.lower()
    hints: list[str] = []
    for canonical, triggers in _SECTION_MAP:
        if any(re.search(rf"\b{re.escape(tr)}\b", lowered) for tr in triggers):
            hints.append(canonical)
    # Explicit "section 3" / "section 2.1"
    sec_num = re.search(r"\bsection\s+(\d+(?:\.\d+)*)\b", lowered)
    if sec_num:
        hints.append(f"section {sec_num.group(1)}")
    return hints


_GIBBERISH_TOKENS = {
    "asdf", "asdasd", "asdfgh", "qwerty", "qwertz", "zxcv", "zxcvb",
    "hjkl", "jkjlk", "jkl", "testing123", "test123", "blabla", "blahblah",
}
_TECH_NO_VOWEL_ACRONYMS = {
    "ml", "nlp", "llm", "llms", "cnn", "cnns", "rnn", "rnns", "gnn", "gnns",
    "lstm", "hnsw", "bm25", "sql", "svm", "svms", "mlp", "dml", "tpu", "gpu",
    "cpu", "api", "http", "html", "css", "json", "xml", "pdf", "ocr", "fft",
    "pca", "svd", "mcmc", "kdd", "cvpr", "icml", "iclr", "acl", "emnlp", "www",
}


def _looks_unclear_noise(clean: str) -> bool:
    """Catch accidental single-token keysmashes without misclassifying real acronyms."""
    tokens = clean.split()
    if len(tokens) != 1:
        return False
    tok = re.sub(r"[^A-Za-z0-9]", "", tokens[0]).lower()
    if not tok:
        return True
    if tok in _GIBBERISH_TOKENS:
        return True
    if tok in _TECH_NO_VOWEL_ACRONYMS or tokens[0].isupper():
        return False
    if len(tok) >= 4 and not re.search(r"[aeiouy0-9]", tok):
        # Likely random consonant mash like "jkjlk" or "bcdfg" when typed lowercase
        return True
    if len(tok) >= 6 and len(set(tok)) <= 2:
        return True
    return False


def detect_intent(
    question: str,
    *,
    paper_id: int | None = None,
    compare_paper_ids: Sequence[int] | None = None,
    full_document: bool = False,
    history: Sequence[dict[str, str]] | None = None,
) -> IntentDecision:
    """Classify a user message into academic assistant intents cleanly and accurately."""
    raw_clean = " ".join((question or "").split()).strip()
    if not raw_clean:
        return IntentDecision(
            intent="unclear",
            use_rag=False,
            search_query="",
            reason="Empty prompt.",
        )

    if len(raw_clean) < 2 or not re.search(r"[A-Za-z0-9]", raw_clean) or _looks_unclear_noise(raw_clean):
        return IntentDecision(
            intent="unclear",
            use_rag=False,
            search_query=raw_clean,
            reason="Unclear or non-meaningful prompt.",
        )

    clean = _normalize_query_typos(raw_clean)
    search_clean = _clean_search_text(raw_clean)

    # 1. Pure greeting -> natural introduction, zero PDF retrieval
    if _GREETING_RE.match(clean):
        return IntentDecision(
            intent="greeting",
            use_rag=False,
            search_query=clean,
            reason="Greeting detected; no document search needed.",
        )

    # 2. Multi-paper comparison
    if compare_paper_ids and len(compare_paper_ids) >= 2:
        return IntentDecision(
            intent="document_comparison",
            use_rag=True,
            search_query=search_clean,
            reason=f"Explicit multi-paper comparison across {len(compare_paper_ids)} documents.",
        )

    # Extract structural cues
    page_matches = _PAGE_RE.findall(clean)
    page_numbers: list[int] = []
    for p1, p2 in page_matches:
        start_p = int(p1)
        end_p = int(p2) if p2 else start_p
        for num in range(start_p, min(end_p, start_p + 10) + 1):
            if num not in page_numbers and num >= 1:
                page_numbers.append(num)

    section_hints = _extract_section_hints(clean)
    has_doc_ref = bool(_DOC_REF_RE.search(clean))
    has_library_cue = bool(_LIBRARY_CUE_RE.search(clean))
    wants_compare = bool(_COMPARE_RE.search(clean))
    wants_full_summary = bool(_FULL_SUMMARY_RE.search(clean))
    wants_questions = bool(_QUESTION_GEN_RE.search(clean))
    wants_excerpt = bool(
        _EXCERPT_PROMPT_RE.search(clean)
        or (len(raw_clean) >= 80 and (":" in raw_clean or "[S" in raw_clean or "\n" in (question or "")) and not raw_clean.endswith("?"))
    )
    term_match = _TERM_QUERY_RE.match(clean)
    explain_concept = _EXPLAIN_CONCEPT_RE.match(clean)

    # Look at prior conversational context to determine follow-up behavior
    last_user_msg = ""
    last_assistant_used_rag = False
    if history:
        for item in reversed(history):
            if not last_user_msg and item.get("role") == "user" and item.get("content"):
                last_user_msg = str(item["content"])
            if item.get("role") == "assistant":
                last_assistant_used_rag = bool(item.get("sources")) or item.get("intent") in {
                    "pdf_summary",
                    "pdf_question",
                    "specific_term",
                    "page_question",
                    "section_question",
                    "document_comparison",
                    "question_generation",
                    "excerpt_explanation",
                }
                break

    # 3. Document-specific structural requests
    explicitly_pdf_only = bool(
        page_numbers
        or wants_full_summary
        or (has_doc_ref and not term_match)
        or (section_hints and (has_doc_ref or paper_id is not None))
    )

    if page_numbers and not paper_id:
        return IntentDecision(
            intent="page_question",
            use_rag=True,
            search_query=search_clean,
            page_numbers=page_numbers,
            needs_pdf_selection=True,
            reason="Page question requires an active or selected PDF.",
        )

    if page_numbers and paper_id:
        return IntentDecision(
            intent="page_question",
            use_rag=True,
            search_query=search_clean,
            page_numbers=page_numbers,
            reason=f"Page-specific question on page(s) {page_numbers}.",
        )

    # Question generation (keep user's real request even when Read whole paper is ON)
    if wants_questions:
        use_rag = bool(paper_id is not None or has_doc_ref or has_library_cue or last_assistant_used_rag)
        return IntentDecision(
            intent="question_generation",
            use_rag=use_rag,
            search_query=search_clean,
            section_hints=section_hints,
            reason="Generating grounded comprehension/research questions.",
        )

    # Pasted paper excerpt or snippet explanation
    if wants_excerpt:
        has_inline_snippet = len(raw_clean) >= 75 or ":" in raw_clean or "\n" in (question or "")
        if not paper_id and not has_inline_snippet and not last_assistant_used_rag:
            return IntentDecision(
                intent="excerpt_explanation",
                use_rag=True,
                search_query=search_clean,
                section_hints=section_hints,
                needs_pdf_selection=True,
                reason="Paragraph/excerpt explanation requires selecting a PDF or pasting the excerpt text.",
            )
        use_rag = bool(paper_id is not None or has_doc_ref or has_library_cue or last_assistant_used_rag)
        return IntentDecision(
            intent="excerpt_explanation",
            use_rag=use_rag,
            search_query=search_clean,
            section_hints=section_hints,
            reason="Explaining and contextualizing pasted excerpt/snippet.",
        )

    # Compare two sections inside an active paper
    if wants_compare and section_hints and len(section_hints) >= 2 and paper_id is not None:
        return IntentDecision(
            intent="section_question",
            use_rag=True,
            search_query=search_clean,
            section_hints=section_hints,
            reason="Comparing multiple sections inside selected paper.",
        )

    if wants_compare and ("paper" in clean.lower() or "document" in clean.lower()) and not (compare_paper_ids and len(compare_paper_ids) >= 2):
        return IntentDecision(
            intent="document_comparison",
            use_rag=True,
            search_query=search_clean,
            needs_pdf_selection=(paper_id is None),
            reason="Document comparison requested.",
        )

    # Explicit PDF summary or "what is this paper about" / "explain this PDF"
    if wants_full_summary:
        return IntentDecision(
            intent="pdf_summary",
            use_rag=True,
            search_query=search_clean,
            section_hints=section_hints,
            needs_pdf_selection=(paper_id is None and not has_library_cue and not last_assistant_used_rag and not full_document),
            reason="Full-document summary/overview requested.",
        )

    # Section-specific queries BEFORE specific_term (e.g. "Explain the methodology", "What dataset did they use?", "What are its limitations?")
    if section_hints:
        if paper_id is not None or has_doc_ref or has_library_cue or last_assistant_used_rag:
            return IntentDecision(
                intent="section_question",
                use_rag=True,
                search_query=search_clean,
                section_hints=section_hints,
                reason=f"Section-targeted PDF question: {', '.join(section_hints)}.",
            )
        if history and last_user_msg and _FOLLOWUP_RE.search(clean):
            return IntentDecision(
                intent="follow_up",
                use_rag=False,
                search_query=f"{_clean_search_text(last_user_msg)} — Follow-up: {search_clean}".strip(),
                section_hints=section_hints,
                resolved_from_followup=True,
                reason="Follow-up asking about aspects/limitations of previous general topic.",
            )
        return IntentDecision(
            intent="section_question",
            use_rag=True,
            search_query=search_clean,
            section_hints=section_hints,
            needs_pdf_selection=True,
            reason="Section-focused question without an active PDF selected.",
        )

    # Ambiguous pronoun/concept references without identifiable prior subject or PDF
    if re.search(r"\b(?:this|that)\s+concept\b", clean, re.IGNORECASE) and not last_user_msg and paper_id is None:
        return IntentDecision(
            intent="unclear",
            use_rag=False,
            search_query=search_clean,
            reason="Referenced concept is ambiguous without prior context or selected PDF.",
        )

    # 4. Specific term / concept lookup (rejecting pronouns/generic document words!)
    term_candidate = None
    if term_match:
        term_candidate = next((g.strip() for g in term_match.groups() if g and g.strip()), None)
    elif explain_concept:
        term_candidate = explain_concept.group(1).strip()

    if term_candidate:
        normalized_term = " ".join(term_candidate.lower().split())
        if normalized_term in _NON_TERM_REFERENTIALS or re.fullmatch(r"(?:this|that|it|its|they|their)(?:\s+\w+)?", normalized_term):
            term_candidate = None

    if term_candidate and not wants_compare:
        if paper_id is None and not has_doc_ref and not has_library_cue:
            intent_kind: IntentKind = "general_explanation" if explain_concept else "general_question"
            return IntentDecision(
                intent=intent_kind,
                use_rag=False,
                search_query=clean,
                term_target=term_candidate,
                reason="No PDF selected; answering general academic question from model knowledge.",
            )
        return IntentDecision(
            intent="specific_term",
            use_rag=True,
            search_query=term_candidate,
            term_target=term_candidate,
            section_hints=section_hints,
            reason=f"Specific term lookup for '{term_candidate}' inside active PDF.",
        )

    # 5. Follow-up resolution using conversation history
    if history and _FOLLOWUP_RE.search(clean) and not has_library_cue:
        expanded_query = f"{_clean_search_text(last_user_msg)} — Follow-up: {search_clean}".strip() if last_user_msg else search_clean
        if paper_id is not None or has_doc_ref or section_hints or last_assistant_used_rag:
            return IntentDecision(
                intent="follow_up",
                use_rag=bool(paper_id is not None or has_doc_ref or last_assistant_used_rag or has_library_cue),
                search_query=expanded_query,
                section_hints=section_hints,
                resolved_from_followup=True,
                reason="Follow-up continuing previous document-grounded conversation.",
            )
        return IntentDecision(
            intent="follow_up",
            use_rag=False,
            search_query=clean,
            resolved_from_followup=True,
            reason="Follow-up continuing previous general academic conversation.",
        )

    # Unresolved referential phrase with neither active PDF nor prior history
    if (has_doc_ref or re.search(r"^\s*(?:what\s+(?:about|does)\s+(?:this|it)|explain\s+(?:this|it|that))\b", clean, re.IGNORECASE)) and paper_id is None and not last_user_msg:
        return IntentDecision(
            intent="unclear",
            use_rag=True,
            search_query=search_clean,
            needs_pdf_selection=True,
            reason="Referential query requires selecting a PDF or naming the topic.",
        )

    # 7. General academic vs PDF-grounded fallback
    if full_document or paper_id is not None or has_doc_ref or has_library_cue or explicitly_pdf_only:
        return IntentDecision(
            intent="pdf_summary" if "summar" in clean.lower() else "pdf_question",
            use_rag=True,
            search_query=search_clean,
            section_hints=section_hints,
            reason="PDF/library question routed to hybrid retrieval.",
        )

    return IntentDecision(
        intent="general_question",
        use_rag=False,
        search_query=clean,
        reason="General academic/technical question routed to general knowledge.",
    )
