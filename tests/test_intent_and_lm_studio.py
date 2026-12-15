"""Tests for LM Studio OpenAI-compatible client, AIProviderRouter, Intent Detection & RAG behaviors."""

from __future__ import annotations

from typing import Any

import httpx as real_httpx
import pytest

from research_pipeline.config import Settings
from research_pipeline.rag.gemini_client import GeminiClient
from research_pipeline.rag.intent import detect_intent
from research_pipeline.rag.lm_studio import AIProviderRouter, LMStudioClient
from research_pipeline.rag.qa_pipeline import ResearchQAPipeline


class _LocalStubEmbedder:
    def embed_query(self, question: str) -> list[float]:
        return [0.1] * 384


class _LocalStubStore:
    def ensure_schema(self) -> None:
        return None

    def get_paper_passages(self, paper_id: int):
        return self.search_passages([0.1] * 384, paper_id=paper_id)

    def search_passages(self, query_embedding, *, query_text=None, top_k=5, source_filter=None, paper_id=None, authorized_user_id=None):
        return [
            {
                "passage_id": 10,
                "paper_id": 1,
                "chunk_index": 0,
                "section_title": "3.2 Attention",
                "page_start": 3,
                "page_end": 4,
                "passage": "Scaled dot-product attention computes compatibility via queries and keys.",
                "title": "Attention Is All You Need",
                "authors": ["Ashish Vaswani"],
                "year": 2017,
                "doi": None,
                "arxiv_id": "1706.03762",
                "openalex_id": None,
                "source": "arxiv",
                "source_id": "1706.03762",
                "url": "https://arxiv.org/pdf/1706.03762.pdf",
                "pdf_path": "data/papers/arxiv/1706.03762.pdf",
                "similarity": 0.91,
            }
        ]


def test_lm_studio_client_and_provider_router(monkeypatch) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    def _mock_get(url, headers=None, **kwargs):
        url_s = str(url)
        if url_s.endswith("/v1/models"):
            return real_httpx.Response(
                200,
                json={"data": [{"id": "qwen3.5-4b"}, {"id": "text-embedding-bge-small-en-v1.5"}]},
                request=real_httpx.Request("GET", url),
            )
        return real_httpx.Response(404, request=real_httpx.Request("GET", url))

    def _mock_post(url, headers=None, json=None, **kwargs):
        calls.append((str(url), dict(json or {})))
        return real_httpx.Response(
            200,
            json={
                "model": "qwen3.5-4b",
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "<think>plan</think>RAG retrieves passages before generating [S1].",
                        }
                    }
                ],
            },
            request=real_httpx.Request("POST", url),
        )

    monkeypatch.setattr(real_httpx, "get", _mock_get)
    monkeypatch.setattr(real_httpx, "post", _mock_post)

    lm = LMStudioClient(base_url="http://127.0.0.1:1234/v1", model="qwen3.5-4b")
    health = lm.health_check()
    assert health["reachable"] is True
    assert health["active_model"] == "qwen3.5-4b"

    router = AIProviderRouter(
        provider="lm_studio",
        lm_studio=lm,
        gemini=GeminiClient(api_key=""),
        fallback_to_gemini=True,
    )
    ans, model = router.chat(
        [
            {"role": "user", "content": "Explain RAG."},
            {"role": "assistant", "content": "RAG combines search with LLMs."},
            {"role": "user", "content": "Give me an example."},
        ],
        system_prompt="Be clear.",
    )
    assert "<think>" not in ans
    assert ans == "RAG retrieves passages before generating [S1]."
    assert model == "qwen3.5-4b"
    assert calls[0][0].endswith("/v1/chat/completions")
    assert "/no_think" in calls[0][1]["messages"][0]["content"]
    assert calls[0][1]["reasoning_effort"] == "none"


def test_intent_detection_routes_greetings_general_and_pdf_queries() -> None:
    assert detect_intent("Hi").intent == "greeting"
    assert detect_intent("Hi").use_rag is False

    # Random keyboard smashes map cleanly to unclear instead of wasting RAG/LLM turns
    assert detect_intent("jkjlk").intent == "unclear"
    assert detect_intent("jkjlk").use_rag is False
    assert detect_intent("asdasd", paper_id=7).intent == "unclear"

    # Real technical acronyms without vowels remain valid academic queries
    assert detect_intent("What is HNSW?", paper_id=None).intent == "general_question"
    assert detect_intent("HNSW", paper_id=7).intent == "pdf_question"
    assert detect_intent("CNN", paper_id=7).intent == "pdf_question"
    assert detect_intent("NLP", paper_id=None).intent == "general_question"

    gen = detect_intent("What is RAG?", paper_id=None)
    assert gen.intent == "general_question"
    assert gen.use_rag is False

    gen2 = detect_intent("Explain machine learning", paper_id=None)
    assert gen2.intent == "general_explanation"
    assert gen2.use_rag is False

    # Same question WITH an active PDF triggers specific term lookup inside that PDF
    term = detect_intent("What is semantic search?", paper_id=7)
    assert term.intent == "specific_term"
    assert term.use_rag is True
    assert term.term_target == "semantic search"

    page_q = detect_intent("Explain page 3", paper_id=7)
    assert page_q.intent == "page_question"
    assert page_q.page_numbers == [3]
    assert page_q.needs_pdf_selection is False

    page_no_pdf = detect_intent("Explain page 3", paper_id=None)
    assert page_no_pdf.needs_pdf_selection is True

    summary = detect_intent("Summarize this PDF", paper_id=7)
    assert summary.intent == "pdf_summary"
    assert summary.use_rag is True


def test_assistant_behavior_scenarios_greeting_general_term_and_followup(tmp_path) -> None:
    class _SpyRouter:
        def __init__(self) -> None:
            self.last_messages: list[dict[str, str]] = []
            self.calls = 0

        def health_check(self) -> dict[str, Any]:
            return {"reachable": True, "provider": "lm_studio", "active_model": "qwen3.5-4b"}

        def chat(self, messages, *, system_prompt=None, temperature=0.2, max_tokens=None):
            self.calls += 1
            self.last_messages = list(messages)
            last_q = str(messages[-1]["content"])
            if "attention" in last_q.lower() and "[S1]" in last_q:
                return "Scaled dot-product attention computes compatibility using queries and keys [S1].", "qwen3.5-4b"
            if "quantum gravity" in last_q.lower():
                return "Quantum gravity aims to unify quantum mechanics with general relativity.", "qwen3.5-4b"
            return "RAG pairs document retrieval with an LLM so answers stay factual.", "qwen3.5-4b"

    cfg = Settings(
        data_dir=tmp_path / "data",
        papers_dir=tmp_path / "data" / "papers",
        library_inbox_dir=tmp_path / "data" / "library",
    )
    spy = _SpyRouter()
    qa = ResearchQAPipeline(
        cfg,
        embedder=_LocalStubEmbedder(),  # type: ignore[arg-type]
        store=_LocalStubStore(),  # type: ignore[arg-type]
        llm_client=spy,  # type: ignore[arg-type]
    )

    # Scenario 6: Greeting does NOT trigger PDF search or LLM call
    g = qa.ask("Hi")
    assert g.intent == "greeting"
    assert "Research Commons for XYZ University AI Research Assistant" in g.answer
    assert g.sources == []
    assert spy.calls == 0

    # Scenario 7: General question receives direct academic answer without PDF passages
    gen = qa.ask("What is RAG?")
    assert gen.intent == "general_question"
    assert gen.sources == []
    assert gen.verified_citations == []
    assert spy.calls == 1

    # Scenario 11: Follow-up preserves conversational memory
    fu = qa.ask(
        "Give me an example",
        history=[
            {"role": "user", "content": "What is RAG?"},
            {"role": "assistant", "content": gen.answer, "intent": "general_question", "sources": []},
        ],
    )
    assert fu.intent == "follow_up"
    assert fu.sources == []
    assert len(spy.last_messages) == 3

    # Scenario 8 & 10: Specific PDF term retrieves only focused chunk with real page span
    term_hit = qa.ask("What is attention?", paper_id=1)
    assert term_hit.intent == "specific_term"
    assert term_hit.verified_citations == ["S1"]
    assert term_hit.sources[0].page_start == 3

    # Scenario 12: Assistant admits when the selected PDF lacks the requested term
    missing = qa.ask("What is quantum gravity?", paper_id=1)
    assert missing.sources == []
    assert missing.verified_citations == []
    assert "does not contain sufficient information" in missing.answer
    assert "Additional Background" in missing.answer


def test_dual_llm_hybrid_routing_and_new_intents(monkeypatch, tmp_path) -> None:
    import httpx as real_httpx

    # 1. Typo normalization, question generation, and excerpt explanation intents (including Read Whole Paper ON)
    assert detect_intent("explzin me this", paper_id=7).intent == "pdf_summary"
    qgen = detect_intent("generate some questions based on this", paper_id=7, full_document=True)
    assert qgen.intent == "question_generation"
    assert qgen.use_rag is True

    exc = detect_intent(
        'ecise Manipulation: ViP achieved results competitive with "specialized" policies (R3M) [S2].',
        paper_id=7,
        full_document=True,
    )
    assert exc.intent == "excerpt_explanation"
    assert "[S2]" not in exc.search_query

    # 2. Hybrid router sends complex/long-context tasks to Gemini and fast Q&A to local Qwen 3.5-4B
    def _mock_get(url, headers=None, **kwargs):
        u = str(url)
        if u.endswith("/v1/models"):
            return real_httpx.Response(200, json={"data": [{"id": "qwen3.5-4b"}]}, request=real_httpx.Request("GET", url))
        if u.endswith("/api/v0/models"):
            return real_httpx.Response(
                200,
                json={"data": [{"id": "qwen3.5-4b", "state": "loaded", "type": "vlm", "loaded_context_length": 8192}]},
                request=real_httpx.Request("GET", url),
            )
        return real_httpx.Response(404, request=real_httpx.Request("GET", url))

    monkeypatch.setattr(real_httpx, "get", _mock_get)

    lm = LMStudioClient(base_url="http://127.0.0.1:1234/v1", model="qwen3.5-4b")
    gem = GeminiClient(api_key="AQ.test-key", model="gemini-3-flash-preview")
    router = AIProviderRouter(provider="auto", lm_studio=lm, gemini=gem, fallback_to_gemini=True)

    assert router.select_preferred_provider(task_intent="general_question", estimated_tokens=300) == "lm_studio"
    assert router.select_preferred_provider(task_intent="question_generation", full_document=True) == "gemini"
    assert router.select_preferred_provider(task_intent="pdf_question", estimated_tokens=7500) == "gemini"
    assert router.select_preferred_provider(task_intent="question_generation", provider_override="lm_studio") == "lm_studio"

    # 3. Verify `qa.ask` with `full_document=True` + "generate some questions" preserves QUESTION_GEN prompt
    recorded_prompts: list[str] = []

    class _CaptureRouter(AIProviderRouter):
        def chat(self, messages, *, system_prompt=None, **kwargs):
            recorded_prompts.append(system_prompt or "")
            return "### Conceptual & Core Understanding\n1. **Why attention?** Scaled dot-product matches queries/keys [S1].", "gemini-3-flash-preview"

    cfg = Settings(
        data_dir=tmp_path / "data",
        papers_dir=tmp_path / "data" / "papers",
        library_inbox_dir=tmp_path / "data" / "library",
    )
    qa = ResearchQAPipeline(
        cfg,
        embedder=_LocalStubEmbedder(),  # type: ignore[arg-type]
        store=_LocalStubStore(),  # type: ignore[arg-type]
        llm_client=_CaptureRouter(provider="auto", lm_studio=lm, gemini=gem),
    )
    res = qa.ask("generate some questions based on this", paper_id=1, full_document=True)
    assert res.intent == "question_generation"
    assert "### Research Problem" not in recorded_prompts[0]
    assert "Conceptual & Core Understanding" in recorded_prompts[0]
    assert res.verified_citations == ["S1"]


def test_f8_complete_intent_context_and_clarification_regressions(tmp_path) -> None:
    """Verify all 12 official F8 prompts, referential resolution, ambiguous clarification, and anti-'this about' fix."""
    # 1. Exact prompt routing checks
    assert detect_intent("Hi.", paper_id=5).intent == "greeting"
    assert detect_intent("Hi.", paper_id=5).use_rag is False
    assert detect_intent("Hello.", paper_id=5).intent == "greeting"
    assert detect_intent("What can you do?", paper_id=5).intent == "greeting"

    exp_rag = detect_intent("Explain RAG.", paper_id=None)
    assert exp_rag.intent == "general_explanation"
    assert exp_rag.use_rag is False

    what_paper = detect_intent("What is this paper about?", paper_id=5)
    assert what_paper.intent == "pdf_summary"
    assert what_paper.use_rag is True
    assert what_paper.term_target is None  # Must NEVER extract "this about" as a lookup term!

    exp_pdf = detect_intent("Explain this PDF.", paper_id=5)
    assert exp_pdf.intent == "pdf_summary"
    assert exp_pdf.use_rag is True

    diff = detect_intent("What is diffusion?", paper_id=None)
    assert diff.intent == "general_question"
    assert diff.use_rag is False

    meth = detect_intent("Explain the methodology.", paper_id=5)
    assert meth.intent == "section_question"
    assert "methodology" in meth.section_hints
    assert meth.term_target is None

    dset = detect_intent("What dataset did they use?", paper_id=5)
    assert dset.intent == "section_question"
    assert "dataset" in dset.section_hints

    pg5 = detect_intent("Explain page 5.", paper_id=5)
    assert pg5.intent == "page_question"
    assert pg5.page_numbers == [5]

    lim = detect_intent("What are its limitations?", paper_id=5)
    assert lim.intent == "section_question"
    assert "limitations" in lim.section_hints

    para = detect_intent("Explain this particular paragraph.", paper_id=5)
    assert para.intent == "excerpt_explanation"

    # 2. Ambiguous referential without document or conversation history asks clarification
    amb = detect_intent("What does this concept mean?", paper_id=None, history=[])
    assert amb.intent == "unclear"

    amb_pdf = detect_intent("What is this paper about?", paper_id=None, history=[])
    assert amb_pdf.needs_pdf_selection is True

    # 3. End-to-end QA verification ensuring "What is this paper about?" produces real summary, never "explaining this about"
    class _SummarySpy:
        def health_check(self) -> dict[str, Any]:
            return {"reachable": True, "provider": "lm_studio", "active_model": "qwen3.5-4b"}

        def chat(self, messages, *, system_prompt=None, temperature=0.2, max_tokens=None):
            return (
                "### Overview\nThis paper proposes scaled dot-product attention for sequence transduction [S1].",
                "qwen3.5-4b",
            )

    cfg = Settings(
        data_dir=tmp_path / "data",
        papers_dir=tmp_path / "data" / "papers",
        library_inbox_dir=tmp_path / "data" / "library",
    )
    qa = ResearchQAPipeline(
        cfg,
        embedder=_LocalStubEmbedder(),  # type: ignore[arg-type]
        store=_LocalStubStore(),  # type: ignore[arg-type]
        llm_client=_SummarySpy(),  # type: ignore[arg-type]
    )
    summary_res = qa.ask("What is this paper about?", paper_id=1)
    assert "explaining this about" not in summary_res.answer.lower()
    assert summary_res.intent == "pdf_summary"
    assert summary_res.verified_citations == ["S1"]
    assert summary_res.sources[0].title == "Attention Is All You Need"
    assert summary_res.sources[0].page_start == 3

    clarify_res = qa.ask("Explain this concept", paper_id=None, history=[])
    assert clarify_res.sources == []
    assert "which" in clarify_res.answer.lower() or "concept" in clarify_res.answer.lower() or "select" in clarify_res.answer.lower()
