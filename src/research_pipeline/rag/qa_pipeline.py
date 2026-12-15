"""Pipeline B orchestrator: Intent Router -> General AI / Access-Scoped Hybrid RAG -> Verified Citations."""

from __future__ import annotations

from collections import Counter
import re
from typing import Any, Sequence

from research_pipeline.chunking.text_chunker import estimate_token_count
from research_pipeline.config import Settings
from research_pipeline.embedding import BgeSmallEmbedder, build_embedder
from research_pipeline.models import AnswerResult, RetrievedPassage
from research_pipeline.rag.context import (
    FULL_SUMMARY_SYSTEM_PROMPT,
    GENERAL_SYSTEM_PROMPT,
    GREETING_RESPONSE,
    SYSTEM_MAP_PROMPT,
    SYSTEM_PROMPT,
    build_batch_extract_prompt,
    build_context_prompt,
    build_intent_prompt,
    build_synthesis_prompt,
    verify_and_clean_citations,
)
from research_pipeline.rag.gemini_client import GeminiClient
from research_pipeline.rag.intent import IntentDecision, detect_intent
from research_pipeline.rag.lm_studio import AIProviderRouter, LMStudioClient
from research_pipeline.storage import PostgresVectorStore

_SECTION_ALIASES: dict[str, tuple[str, ...]] = {
    "methodology": ("method", "methodology", "approach", "architecture", "framework", "proposed", "model", "algorithm"),
    "dataset": ("dataset", "datasets", "data", "corpus", "benchmark", "benchmarks", "experiment", "experiments", "evaluation"),
    "limitations": ("limitation", "limitations", "weakness", "drawback", "discussion", "conclusion", "future work"),
    "results": ("result", "results", "findings", "evaluation", "experiment", "experiments", "performance", "metrics"),
    "conclusion": ("conclusion", "conclusions", "summary", "discussion"),
    "future work": ("future work", "future research", "future direction", "conclusion", "discussion"),
    "contributions": ("contribution", "contributions", "introduction", "abstract"),
    "objectives": ("objective", "objectives", "introduction", "problem", "goal"),
}


_STOPWORDS = {
    "what", "is", "are", "the", "a", "an", "in", "of", "and", "or", "to", "for",
    "this", "that", "how", "does", "explain", "define", "meaning", "pdf", "paper",
    "give", "me", "example", "simpler", "elaborate", "details", "why", "mean",
    "follow", "up", "about", "some", "questions", "generate", "based",
}


def _row_to_passage(row: dict[str, Any], citation_num: int) -> RetrievedPassage:
    return RetrievedPassage(
        citation_id=f"S{citation_num}",
        passage_id=int(row["passage_id"]),
        paper_id=int(row["paper_id"]),
        title=str(row["title"]),
        authors=list(row.get("authors") or []),
        year=row.get("year"),
        doi=row.get("doi"),
        arxiv_id=row.get("arxiv_id"),
        openalex_id=row.get("openalex_id"),
        source=str(row["source"]),
        source_id=row.get("source_id"),
        url=row.get("url"),
        pdf_path=str(row["pdf_path"]),
        section_title=row.get("section_title"),
        page_start=int(row["page_start"]),
        page_end=int(row["page_end"]),
        passage=str(row["passage"]),
        similarity=float(row.get("similarity", 1.0)),
    )


def _group_passages_into_batches(
    passages: list[RetrievedPassage],
    max_batch_tokens: int,
) -> list[list[RetrievedPassage]]:
    batches: list[list[RetrievedPassage]] = []
    current: list[RetrievedPassage] = []
    current_tokens = 0

    for item in passages:
        tok = estimate_token_count(item.passage) + 40
        if current and current_tokens + tok > max_batch_tokens:
            batches.append(current)
            current = []
            current_tokens = 0
        current.append(item)
        current_tokens += tok

    if current:
        batches.append(current)
    return batches


def _has_meaningful_evidence(
    query: str,
    sources: Sequence[RetrievedPassage],
    *,
    term_target: str | None = None,
) -> bool:
    """Check whether retrieved PDF passages actually match the requested term/concept."""
    if not sources:
        return False
    check_text = term_target or query
    tokens = [
        tok.lower()
        for tok in re.findall(r"[A-Za-z0-9][A-Za-z0-9_-]{1,}", check_text)
        if tok.lower() not in _STOPWORDS
    ]
    if not tokens:
        return True

    combined = " ".join(
        f"{s.title} {s.section_title or ''} {s.passage}".lower()
        for s in sources
    )
    phrase = " ".join(tokens)
    if phrase in combined:
        return True
    if term_target:
        if len(tokens) == 1:
            return tokens[0] in combined
        needed = min(len(tokens), max(2, (len(tokens) * 2 + 2) // 3))
        for s in sources:
            sec_txt = f"{s.title} {s.section_title or ''} {s.passage}".lower()
            hits = sum(1 for tok in tokens if tok in sec_txt)
            if hits >= needed:
                return True
        return False
    if any(tok in combined for tok in tokens):
        return True
    max_sim = max(float(s.similarity) for s in sources)
    return max_sim >= 0.56


class ResearchQAPipeline:
    """Runs Pipeline B over authorized papers with intent routing, LM Studio / Gemini & citations."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        embedder: BgeSmallEmbedder | Any | None = None,
        store: PostgresVectorStore | None = None,
        llm_client: Any | None = None,
    ) -> None:
        self.settings = settings or Settings()
        self.embedder = embedder or build_embedder(self.settings)
        self.store = store or PostgresVectorStore(
            self.settings.database_url,
            embedding_dim=self.settings.embedding_dimension,
        )
        if llm_client is not None:
            self.llm_client = llm_client
        else:
            lm_client = LMStudioClient(
                base_url=self.settings.lm_studio_base_url,
                api_key=self.settings.lm_studio_api_key,
                model=self.settings.lm_studio_model,
                timeout=self.settings.lm_studio_timeout_seconds,
                max_tokens=self.settings.lm_studio_max_tokens,
                disable_thinking=self.settings.lm_studio_disable_thinking,
            )
            gemini_client = GeminiClient(
                api_key=self.settings.gemini_api_key,
                model=self.settings.gemini_model,
                base_url=self.settings.gemini_base_url,
                timeout=self.settings.gemini_timeout_seconds,
                thinking_budget=self.settings.gemini_thinking_budget,
            )
            self.llm_client = AIProviderRouter(
                provider=self.settings.llm_provider,
                lm_studio=lm_client,
                gemini=gemini_client,
                fallback_to_gemini=self.settings.llm_fallback_to_gemini,
            )

    def _call_llm(
        self,
        system_prompt: str,
        messages: Sequence[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int | None = None,
        provider_override: str | None = None,
        task_intent: str | None = None,
        full_document: bool = False,
    ) -> tuple[str, str]:
        if hasattr(self.llm_client, "chat"):
            if isinstance(self.llm_client, AIProviderRouter):
                return self.llm_client.chat(
                    messages,
                    system_prompt=system_prompt,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    provider_override=provider_override,
                    task_intent=task_intent,
                    full_document=full_document,
                )
            return self.llm_client.chat(
                messages,
                system_prompt=system_prompt,
                temperature=temperature,
                max_tokens=max_tokens,
            )
        # Compatible fallback for custom single-turn test stubs implementing `.generate_answer`
        if len(messages) == 1:
            user_prompt = str(messages[0].get("content") or "")
        else:
            history_lines = [
                f"{m.get('role', 'user').capitalize()}: {m.get('content', '')}"
                for m in messages[:-1]
            ]
            last_q = str(messages[-1].get("content") or "")
            user_prompt = (
                "Recent conversation context:\n"
                + "\n".join(history_lines)
                + f"\n\nCurrent turn:\n{last_q}"
            )
        return self.llm_client.generate_answer(
            system_prompt,
            user_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
        )

    def _grounded_history_pairs(self, history: Sequence[dict[str, str]] | None) -> list[dict[str, str]]:
        """Extract paired document-grounded history turns cleanly without ungrounded filler."""
        msgs: list[dict[str, str]] = []
        if not history:
            return msgs
        window = list(history[-min(6, self.settings.chat_history_window) :])
        i = 0
        while i < len(window):
            cur = window[i]
            nxt = window[i + 1] if i + 1 < len(window) else None
            if cur.get("role") == "user" and nxt and nxt.get("role") == "assistant":
                if bool(nxt.get("sources")) or "[S" in str(nxt.get("content") or ""):
                    u_txt = str(cur.get("content") or "").strip()
                    a_txt = str(nxt.get("content") or "").strip()
                    if u_txt and a_txt:
                        msgs.append({"role": "user", "content": u_txt})
                        msgs.append({"role": "assistant", "content": a_txt})
                i += 2
            else:
                i += 1
        return msgs

    def _search_scoped(
        self,
        question: str,
        *,
        top_k: int,
        source_filter: str | None = None,
        paper_id: int | None = None,
        authorized_user_id: str | None = None,
    ) -> list[dict[str, Any]]:
        query_vector = self.embedder.embed_query(question)
        try:
            return self.store.search_passages(
                query_vector,
                query_text=question,
                top_k=top_k,
                source_filter=source_filter,
                paper_id=paper_id,
                authorized_user_id=authorized_user_id,
            )
        except TypeError:
            # Compatibility with minimal test stubs that accept original signature
            return self.store.search_passages(
                query_vector,
                query_text=question,
                top_k=top_k,
                source_filter=source_filter,
                paper_id=paper_id,
            )

    def _get_paper_passages_scoped(
        self,
        paper_id: int,
        *,
        authorized_user_id: str | None = None,
    ) -> list[dict[str, Any]]:
        if hasattr(self.store, "user_can_access_document"):
            if not self.store.user_can_access_document(paper_id, authorized_user_id):
                raise PermissionError(f"You do not have access to document #{paper_id}.")
        return self.store.get_paper_passages(paper_id)

    def retrieve(
        self,
        question: str,
        *,
        top_k: int | None = None,
        source_filter: str | None = None,
        paper_id: int | None = None,
        full_document: bool = False,
        authorized_user_id: str | None = None,
        page_numbers: Sequence[int] | None = None,
        section_hints: Sequence[str] | None = None,
        compare_paper_ids: Sequence[int] | None = None,
    ) -> list[RetrievedPassage]:
        """Embed question with BGE-small and retrieve authorized relevant passages."""
        if paper_id is not None and hasattr(self.store, "user_can_access_document"):
            if not self.store.user_can_access_document(int(paper_id), authorized_user_id):
                raise PermissionError(f"You do not have access to document #{paper_id}.")

        if compare_paper_ids and len(compare_paper_ids) >= 2:
            per_doc_k = max(2, min((top_k or 6) // len(compare_paper_ids), 4))
            combined: list[dict[str, Any]] = []
            for pid in compare_paper_ids[:3]:
                if hasattr(self.store, "user_can_access_document"):
                    if not self.store.user_can_access_document(int(pid), authorized_user_id):
                        raise PermissionError(f"You do not have access to document #{pid}.")
                combined.extend(
                    self._search_scoped(
                        question,
                        top_k=per_doc_k,
                        source_filter=None,
                        paper_id=int(pid),
                        authorized_user_id=authorized_user_id,
                    )
                )
            return [_row_to_passage(row, idx) for idx, row in enumerate(combined, start=1)]

        if full_document:
            return self.retrieve_full_document(
                question,
                source_filter=source_filter,
                paper_id=paper_id,
                authorized_user_id=authorized_user_id,
            )

        if page_numbers and paper_id is not None:
            all_rows = self._get_paper_passages_scoped(
                paper_id, authorized_user_id=authorized_user_id
            )
            p_set = set(page_numbers)
            matched_rows = [
                dict(r)
                for r in all_rows
                if any(int(r["page_start"]) <= p <= int(r["page_end"]) for p in p_set)
            ]
            # When a chunk spans multiple pages, replace/refine text with exact `document_pages` content if available
            if matched_rows and hasattr(self.store, "get_document_pages_text"):
                exact_pages = self.store.get_document_pages_text(paper_id, list(p_set))
                if exact_pages and len(p_set) == 1:
                    target_p = next(iter(p_set))
                    if target_p in exact_pages and exact_pages[target_p].strip():
                        first = dict(matched_rows[0])
                        first["page_start"] = target_p
                        first["page_end"] = target_p
                        first["passage"] = exact_pages[target_p].strip()
                        matched_rows = [first]
            if matched_rows:
                return [_row_to_passage(row, idx) for idx, row in enumerate(matched_rows[:12], start=1)]
            return []

        if section_hints and paper_id is not None:
            all_rows = self._get_paper_passages_scoped(
                paper_id, authorized_user_id=authorized_user_id
            )
            alias_terms: list[str] = []
            for h in section_hints:
                low_h = h.lower()
                alias_terms.append(low_h)
                alias_terms.extend(_SECTION_ALIASES.get(low_h, ()))
            hinted: list[dict[str, Any]] = []
            seen_ids: set[int] = set()
            for row in all_rows:
                sec = str(row.get("section_title") or "").lower()
                if any(term in sec for term in alias_terms):
                    hinted.append(row)
                    seen_ids.add(int(row["passage_id"]))
            if len(hinted) < 3:
                expanded_q = f"{question} {' '.join(alias_terms[:6])}".strip()
                k = min(top_k or self.settings.default_top_k, self.settings.max_top_k)
                extra_rows = self._search_scoped(
                    expanded_q,
                    top_k=k,
                    source_filter=source_filter,
                    paper_id=paper_id,
                    authorized_user_id=authorized_user_id,
                )
                for r in extra_rows:
                    pid = int(r["passage_id"])
                    if pid not in seen_ids:
                        hinted.append(r)
                        seen_ids.add(pid)
            if hinted:
                return [_row_to_passage(row, idx) for idx, row in enumerate(hinted[:10], start=1)]

        k = min(top_k or self.settings.default_top_k, self.settings.max_top_k)
        rows = self._search_scoped(
            question,
            top_k=k,
            source_filter=source_filter,
            paper_id=paper_id,
            authorized_user_id=authorized_user_id,
        )
        return [_row_to_passage(row, idx) for idx, row in enumerate(rows, start=1)]

    def retrieve_full_document(
        self,
        question: str,
        *,
        source_filter: str | None = None,
        paper_id: int | None = None,
        authorized_user_id: str | None = None,
    ) -> list[RetrievedPassage]:
        """Load every passage of the authorized selected (or best-matched) paper in reading order."""
        target_paper_id = paper_id
        if target_paper_id is None:
            papers = self.store.list_papers(limit=2)
            if len(papers) == 1 and (not source_filter or papers[0]["source"] == source_filter):
                target_paper_id = int(papers[0]["id"])
            else:
                probe_rows = self._search_scoped(
                    question,
                    top_k=5,
                    source_filter=source_filter,
                    authorized_user_id=authorized_user_id,
                )
                if not probe_rows:
                    return []
                counts = Counter(int(hit["paper_id"]) for hit in probe_rows)
                target_paper_id = counts.most_common(1)[0][0]

        rows = self._get_paper_passages_scoped(
            target_paper_id, authorized_user_id=authorized_user_id
        )
        return [_row_to_passage(row, idx) for idx, row in enumerate(rows, start=1)]

    def ask(
        self,
        question: str,
        *,
        top_k: int | None = None,
        source_filter: str | None = None,
        paper_id: int | None = None,
        full_document: bool = False,
        authorized_user_id: str | None = None,
        history: Sequence[dict[str, str]] | None = None,
        compare_paper_ids: Sequence[int] | None = None,
        force_rag: bool = False,
        provider: str | None = None,
    ) -> AnswerResult:
        """Run intelligent intent-routed QA with Dual-LLM routing, memory, and citations."""
        if force_rag:
            decision = IntentDecision(
                intent="pdf_summary" if full_document else "pdf_question",
                use_rag=True,
                search_query=question.strip(),
                reason="Forced RAG mode.",
            )
        else:
            decision = detect_intent(
                question,
                paper_id=paper_id,
                compare_paper_ids=compare_paper_ids,
                full_document=full_document,
                history=history,
            )

        # Verify document permission explicitly upfront when paper_id is passed
        if paper_id is not None and hasattr(self.store, "user_can_access_document"):
            if not self.store.user_can_access_document(paper_id, authorized_user_id):
                raise PermissionError(f"You do not have access to document #{paper_id}.")

        # Ask user to select/upload a PDF when asking specifically about page/document/section/excerpt with none chosen
        if decision.needs_pdf_selection:
            msg = (
                "Please select or upload a PDF document from the **Active Document** selector first "
                "(or paste the specific paragraph text directly) so I can inspect that exact page, section, or paper."
            )
            return AnswerResult(
                question=question,
                answer=msg,
                sources=[],
                verified_citations=[],
                model=None,
                intent=decision.intent,
                note="Waiting for PDF selection.",
            )

        if decision.intent == "unclear":
            return AnswerResult(
                question=question,
                answer=(
                    "Could you clarify your question? You can ask a general technical/academic question "
                    "or select a PDF and ask for a summary, study questions, methodology, dataset, page, or term explanation."
                ),
                sources=[],
                verified_citations=[],
                model=None,
                intent="unclear",
                note="Clarification requested.",
            )

        # Route A: Pure Greeting -> no PDF search
        if decision.intent == "greeting":
            return AnswerResult(
                question=question,
                answer=GREETING_RESPONSE,
                sources=[],
                verified_citations=[],
                model=None,
                intent="greeting",
                note="Greeting response (no PDF search performed).",
            )

        # Route B: General academic / technical Q&A + general follow-ups (no forced RAG!)
        if not decision.use_rag:
            msgs: list[dict[str, str]] = []
            if history:
                for turn in history[-self.settings.chat_history_window :]:
                    role = str(turn.get("role") or "user")
                    content = str(turn.get("content") or "").strip()
                    if content and role in {"user", "assistant"}:
                        msgs.append({"role": role, "content": content})
            msgs.append({"role": "user", "content": question.strip()})

            answer_text, model_id = self._call_llm(
                GENERAL_SYSTEM_PROMPT,
                msgs,
                temperature=0.3,
                provider_override=provider,
                task_intent=decision.intent,
            )
            cleaned, _ = verify_and_clean_citations(answer_text, set())
            return AnswerResult(
                question=question,
                answer=cleaned,
                sources=[],
                verified_citations=[],
                model=model_id,
                intent=decision.intent,
                provider=getattr(self.llm_client, "last_provider_used", None),
                note="General academic answer (no PDF retrieval needed).",
            )

        # Route C: PDF-Grounded RAG (hybrid retrieval / specific term / page / section / questions / excerpt / full doc)
        use_full_context = bool(
            full_document
            or (paper_id is not None and decision.intent in {"pdf_summary", "question_generation"})
        )
        effective_top_k = top_k
        if decision.intent == "specific_term" and not effective_top_k:
            effective_top_k = min(3, self.settings.max_top_k)
        elif decision.intent in {"question_generation", "excerpt_explanation"} and not effective_top_k:
            effective_top_k = min(8, self.settings.max_top_k)

        sources = self.retrieve(
            decision.search_query,
            top_k=effective_top_k,
            source_filter=source_filter,
            paper_id=paper_id,
            full_document=use_full_context,
            authorized_user_id=authorized_user_id,
            page_numbers=decision.page_numbers or None,
            section_hints=decision.section_hints or None,
            compare_paper_ids=compare_paper_ids,
        )

        if not sources:
            return AnswerResult(
                question=question,
                answer=(
                    "I could not find relevant passages in your accessible research library for that request. "
                    "Please check that the document finished processing or try rephrasing."
                ),
                sources=[],
                verified_citations=[],
                model=None,
                intent=decision.intent,
                note="No matching accessible passages were retrieved.",
            )

        # Specific term lookup honesty guard
        if decision.intent == "specific_term" and not _has_meaningful_evidence(
            decision.search_query, sources, term_target=decision.term_target
        ):
            target = decision.term_target or question.strip()
            paper_title = sources[0].title if sources else "the selected PDF"
            bg_answer, model_id = self._call_llm(
                GENERAL_SYSTEM_PROMPT,
                [{"role": "user", "content": f"Briefly explain the concept '{target}' in plain English."}],
                temperature=0.25,
                max_tokens=1200,
                provider_override=provider,
                task_intent="specific_term",
            )
            cleaned_bg, _ = verify_and_clean_citations(bg_answer, set())
            honest_reply = (
                f"The selected document (**{paper_title}**) does not contain sufficient information explaining **{target}**.\n\n"
                f"### Additional Background (General Knowledge)\n{cleaned_bg}"
            )
            return AnswerResult(
                question=question,
                answer=honest_reply,
                sources=[],
                verified_citations=[],
                model=model_id,
                intent="specific_term",
                provider=getattr(self.llm_client, "last_provider_used", None),
                note="Term not found in selected PDF; labeled general background provided.",
            )

        # General PDF question insufficient evidence check only when BOTH keywords and semantic match are very weak
        if (
            paper_id is not None
            and not use_full_context
            and decision.intent == "pdf_question"
            and max(float(s.similarity) for s in sources) < 0.34
            and not _has_meaningful_evidence(decision.search_query, sources)
        ):
            paper_title = sources[0].title
            return AnswerResult(
                question=question,
                answer=(
                    f"The available content in **{paper_title}** does not contain enough information "
                    "to establish an answer to this specific question. Try asking about the paper's "
                    "abstract, methodology, experiments, or limitations, or clear the PDF selector for a general answer."
                ),
                sources=sources,
                verified_citations=[],
                model=None,
                intent=decision.intent,
                note="Selected PDF lacks sufficient evidence for this query.",
            )

        if use_full_context:
            raw_answer, model_id = self._answer_full_document(
                question,
                sources,
                intent=decision.intent,
                history=history,
                provider=provider,
                term_target=decision.term_target,
                page_numbers=decision.page_numbers,
                section_hints=decision.section_hints,
            )
            mode_note = f"Read full paper ({len(sources)} passages across pages 1-{sources[-1].page_end})."
        else:
            sys_prompt, turn_prompt = build_intent_prompt(
                question,
                sources,
                intent=decision.intent,
                term_target=decision.term_target,
                page_numbers=decision.page_numbers,
                section_hints=decision.section_hints,
            )
            msgs = self._grounded_history_pairs(history)
            msgs.append({"role": "user", "content": turn_prompt})
            raw_answer, model_id = self._call_llm(
                sys_prompt,
                msgs,
                temperature=0.2,
                provider_override=provider,
                task_intent=decision.intent,
            )
            mode_note = f"Sources ranked by hybrid pgvector + keyword search ({decision.intent})."

        valid_labels = {src.citation_id for src in sources}
        cleaned_answer, verified_labels = verify_and_clean_citations(raw_answer, valid_labels)
        cited_set = set(verified_labels)
        for src in sources:
            src.cited = src.citation_id in cited_set

        return AnswerResult(
            question=question,
            answer=cleaned_answer,
            sources=sources,
            verified_citations=verified_labels,
            model=model_id,
            intent=decision.intent,
            provider=getattr(self.llm_client, "last_provider_used", None),
            note=mode_note,
        )

    def _answer_full_document(
        self,
        question: str,
        sources: list[RetrievedPassage],
        *,
        intent: str = "pdf_summary",
        history: Sequence[dict[str, str]] | None = None,
        provider: str | None = None,
        term_target: str | None = None,
        page_numbers: Sequence[int] | None = None,
        section_hints: Sequence[str] | None = None,
    ) -> tuple[str, str]:
        """Intent-preserving single-pass (Gemini) or question-aware map-reduce (local Qwen 3.5) QA."""
        wants_refs = any(k in question.lower() for k in ("reference", "citation", "bibliography"))
        readable = [
            src
            for src in sources
            if wants_refs or str(src.section_title or "").lower() not in {"references", "bibliography"}
        ] or sources

        total_tokens = sum(estimate_token_count(src.passage) + 40 for src in readable)
        configured_budget = self.settings.full_doc_batch_tokens
        if hasattr(self.llm_client, "context_budget_for_request"):
            effective_budget = self.llm_client.context_budget_for_request(
                task_intent=intent,
                estimated_tokens=total_tokens,
                full_document=True,
                provider_override=provider,
                configured_full_budget=configured_budget,
            )
        else:
            effective_budget = configured_budget

        target_sys_prompt, full_user_prompt = build_intent_prompt(
            question,
            readable,
            intent=intent,
            term_target=term_target,
            page_numbers=page_numbers,
            section_hints=section_hints,
        )

        if total_tokens <= effective_budget:
            msgs = self._grounded_history_pairs(history)
            msgs.append({"role": "user", "content": full_user_prompt})
            return self._call_llm(
                target_sys_prompt,
                msgs,
                temperature=0.2,
                provider_override=provider,
                task_intent=intent,
                full_document=True,
            )

        # Paper exceeds active provider's context budget (e.g., forced local Qwen 8K) -> map-reduce
        batch_limit = max(250, effective_budget - 600) if effective_budget >= 2400 else max(150, effective_budget)
        batches = _group_passages_into_batches(readable, max_batch_tokens=batch_limit)
        notes: list[str] = []
        model_id = ""
        for idx, batch in enumerate(batches, start=1):
            map_prompt = build_batch_extract_prompt(question, batch, idx, len(batches))
            note, model_id = self._call_llm(
                SYSTEM_MAP_PROMPT,
                [{"role": "user", "content": map_prompt}],
                temperature=0.0,
                provider_override=provider,
                task_intent="map_extract",
            )
            cleaned_note, _ = verify_and_clean_citations(note, {b.citation_id for b in batch})
            if cleaned_note and "NO_RELEVANT_INFO" not in cleaned_note.upper():
                notes.append(f"Segment {idx} (pp. {batch[0].page_start}-{batch[-1].page_end}):\n{cleaned_note}")

        if not notes:
            fallback_slice = readable[:6] + readable[-4:]
            _, fb_prompt = build_intent_prompt(
                question,
                fallback_slice,
                intent=intent,
                term_target=term_target,
                page_numbers=page_numbers,
                section_hints=section_hints,
            )
            return self._call_llm(
                target_sys_prompt,
                [{"role": "user", "content": fb_prompt}],
                temperature=0.2,
                provider_override=provider,
                task_intent=intent,
                full_document=True,
            )

        synth_prompt = build_synthesis_prompt(question, sources[0].title, notes, intent=intent)
        return self._call_llm(
            target_sys_prompt,
            [{"role": "user", "content": synth_prompt}],
            temperature=0.2,
            provider_override=provider,
            task_intent=intent,
            full_document=True,
        )
