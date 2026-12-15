"""Tests for Pipeline B: context construction, citation verification, QA flow, and FastAPI."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from research_pipeline.api.main import create_app
from research_pipeline.config import Settings
from research_pipeline.models import RetrievedPassage
from research_pipeline.rag.context import build_context_prompt, verify_and_clean_citations
from research_pipeline.rag.gemini_client import GeminiClient
from research_pipeline.rag.qa_pipeline import ResearchQAPipeline


def _sample_source(citation_id: str = "S1", similarity: float = 0.87) -> RetrievedPassage:
    return RetrievedPassage(
        citation_id=citation_id,
        passage_id=10,
        paper_id=1,
        title="Attention Is All You Need",
        authors=["Ashish Vaswani", "Noam Shazeer"],
        year=2017,
        doi="10.5555/3295222.3295349",
        arxiv_id="1706.03762",
        openalex_id=None,
        source="arxiv",
        source_id="1706.03762",
        url="https://arxiv.org/pdf/1706.03762.pdf",
        pdf_path="data/papers/arxiv/1706.03762.pdf",
        section_title="3.2 Attention",
        page_start=3,
        page_end=4,
        passage="Scaled dot-product attention computes compatibility via queries and keys.",
        similarity=similarity,
    )


def test_build_context_prompt_and_verify_citations() -> None:
    sources = [_sample_source("S1"), _sample_source("S2", 0.75)]
    prompt = build_context_prompt("How does scaled dot-product attention work?", sources)
    assert "[S1]" in prompt
    assert "[S2]" in prompt
    assert "3.2 Attention (pp. 3-4)" in prompt
    assert "Scaled dot-product attention computes compatibility" in prompt

    raw = (
        "<think>Let me analyze the passages.</think>\n"
        "Scaled dot-product attention compares queries with keys [S1] and ignores [S99]. "
        "Multi-head variants extend this [S2, S5]."
    )
    cleaned, verified = verify_and_clean_citations(raw, {"S1", "S2"})
    assert "<think>" not in cleaned
    assert "[S99]" not in cleaned
    assert "[S5]" not in cleaned
    assert "[S1]" in cleaned
    assert "[S2]" in cleaned
    assert verified == ["S1", "S2"]


def test_gemini_client_generate_and_headers(monkeypatch) -> None:
    import httpx as real_httpx

    captured: list[tuple[str, dict[str, str], dict[str, Any]]] = []

    def _mock_post(url, headers=None, json=None, **kwargs):
        captured.append((str(url), dict(headers or {}), dict(json or {})))
        return real_httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": "internal thought", "thought": True},
                                {"text": "Fast grounded answer [S1]."},
                            ]
                        },
                        "finishReason": "STOP",
                    }
                ]
            },
            request=real_httpx.Request("POST", url),
        )

    monkeypatch.setattr(real_httpx, "post", _mock_post)
    client = GeminiClient(
        api_key="AQ.test-key",
        model="models/gemini-3-flash-preview",
        fallback_models=[],
        thinking_budget=0,
    )
    text, model = client.generate_answer("Follow rules.", "Explain Curator [S1].", max_tokens=800)
    assert text == "Fast grounded answer [S1]."
    assert model == "gemini-3-flash-preview"
    assert len(captured) == 1
    url, hdrs, body = captured[0]
    assert url.endswith("/models/gemini-3-flash-preview:generateContent")
    assert hdrs["x-goog-api-key"] == "AQ.test-key"
    assert body["system_instruction"]["parts"][0]["text"] == "Follow rules."
    assert body["generationConfig"]["thinkingConfig"] == {"thinkingBudget": 0}
    assert body["generationConfig"]["maxOutputTokens"] == 800


def test_gemini_client_thinking_retry_and_fallback(monkeypatch) -> None:
    import httpx as real_httpx

    calls: list[tuple[str, bool]] = []

    def _mock_post(url, headers=None, json=None, **kwargs):
        url_str = str(url)
        gen_cfg = (json or {}).get("generationConfig", {})
        has_thinking = "thinkingConfig" in gen_cfg
        calls.append((url_str, has_thinking))

        if "gemini-3-flash-preview" in url_str:
            return real_httpx.Response(
                503,
                json={"error": {"code": 503, "message": "Service unavailable"}},
                request=real_httpx.Request("POST", url),
            )
        if "gemini-3.5-flash-lite" in url_str and has_thinking:
            return real_httpx.Response(
                400,
                json={"error": {"code": 400, "message": "Invalid argument"}},
                request=real_httpx.Request("POST", url),
            )
        return real_httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "Fallback ok [S1]."}]}}]},
            request=real_httpx.Request("POST", url),
        )

    monkeypatch.setattr(real_httpx, "post", _mock_post)
    monkeypatch.setattr("research_pipeline.rag.gemini_client.time.sleep", lambda *_: None)
    client = GeminiClient(
        api_key="AQ.test-key",
        model="gemini-3-flash-preview",
        fallback_models=["gemini-3.5-flash-lite"],
        thinking_budget=0,
    )
    text, model = client.generate_answer("sys", "usr")
    assert text == "Fallback ok [S1]."
    assert model == "gemini-3.5-flash-lite"
    assert calls == [
        ("https://generativelanguage.googleapis.com/v1beta/models/gemini-3-flash-preview:generateContent", True),
        ("https://generativelanguage.googleapis.com/v1beta/models/gemini-3-flash-preview:generateContent", True),
        ("https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent", True),
        ("https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent", False),
    ]

    unconfigured = GeminiClient(api_key="")
    health = unconfigured.health_check()
    assert health["reachable"] is False
    assert "GEMINI_API_KEY" in health["error"]


class _StubQueryEmbedder:
    def embed_query(self, question: str) -> list[float]:
        return [0.1] * 384


class _StubVectorStore:
    def __init__(self) -> None:
        self.chats: dict[int, dict[str, Any]] = {}
        self.profiles: dict[str, dict[str, Any]] = {}
        self._next_chat_id = 1

    def ensure_schema(self) -> None:
        return None

    def get_user_profile(self, user_id: str) -> dict[str, Any] | None:
        return self.profiles.get(user_id)

    def upsert_user_profile(self, **kwargs) -> dict[str, Any]:
        uid = str(kwargs["user_id"])
        row = {**kwargs, "created_at": "2026-11-26T00:00:00Z", "updated_at": "2026-11-26T00:00:00Z"}
        self.profiles[uid] = row
        return row

    def get_stats(self) -> dict[str, Any]:
        return {"paper_count": 1, "passage_count": 1, "by_source": {"arxiv": 1}}

    def list_papers(self, limit: int = 25) -> list[dict[str, Any]]:
        return []

    def delete_paper(self, paper_id: int) -> dict[str, Any] | None:
        return {"id": paper_id, "title": "Attention Is All You Need", "source": "arxiv", "pdf_path": "x"}

    def create_chat(
        self, *, title: str = "New chat", paper_id: int | None = None, user_id: str | None = None
    ) -> dict[str, Any]:
        cid = self._next_chat_id
        self._next_chat_id += 1
        chat = {
            "id": cid,
            "user_id": user_id,
            "title": title,
            "paper_id": paper_id,
            "message_count": 0,
            "created_at": "2026-11-26T00:00:00Z",
            "updated_at": "2026-11-26T00:00:00Z",
            "messages": [],
        }
        self.chats[cid] = chat
        return chat

    def list_chats(self, limit: int = 50, *, user_id: str | None = None) -> list[dict[str, Any]]:
        items = list(reversed(list(self.chats.values())))
        if user_id is not None:
            items = [c for c in items if c.get("user_id") == user_id]
        return items

    def get_chat(self, chat_id: int, *, user_id: str | None = None) -> dict[str, Any] | None:
        chat = self.chats.get(chat_id)
        if not chat:
            return None
        if user_id is not None and chat.get("user_id") != user_id:
            return None
        return chat

    def append_chat_turn(
        self,
        chat_id: int,
        *,
        question: str,
        answer: str,
        model: str | None = None,
        caption: str | None = None,
        sources: list[dict[str, Any]] | None = None,
        verified_citations: list[str] | None = None,
        paper_id: int | None = None,
    ) -> bool:
        chat = self.chats.get(chat_id)
        if not chat:
            return False
        if chat["title"] == "New chat":
            chat["title"] = question[:40]
        chat["messages"].append(
            {
                "id": len(chat["messages"]) + 1,
                "chat_id": chat_id,
                "role": "user",
                "content": question,
                "model": None,
                "caption": None,
                "sources": [],
                "verified_citations": [],
                "created_at": "2026-11-26T00:00:00Z",
            }
        )
        chat["messages"].append(
            {
                "id": len(chat["messages"]) + 1,
                "chat_id": chat_id,
                "role": "assistant",
                "content": answer,
                "model": model,
                "caption": caption,
                "sources": sources or [],
                "verified_citations": verified_citations or [],
                "created_at": "2026-11-26T00:00:00Z",
            }
        )
        chat["message_count"] = len(chat["messages"])
        return True

    def delete_chat(self, chat_id: int, *, user_id: str | None = None) -> bool:
        chat = self.chats.get(chat_id)
        if not chat or (user_id is not None and chat.get("user_id") != user_id):
            return False
        return self.chats.pop(chat_id, None) is not None

    def search_passages(
        self,
        query_embedding,
        *,
        query_text: str | None = None,
        top_k: int = 5,
        source_filter: str | None = None,
        paper_id: int | None = None,
    ):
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

    def get_paper_passages(self, paper_id: int) -> list[dict[str, Any]]:
        long_a = "Scaled dot-product attention uses queries and keys. " * 25
        long_b = "Multi-head attention projects queries, keys, and values in parallel. " * 25
        return [
            {
                "passage_id": 10,
                "paper_id": paper_id,
                "chunk_index": 0,
                "section_title": "1. Introduction",
                "page_start": 1,
                "page_end": 1,
                "token_count": 200,
                "passage": long_a.strip(),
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
                "similarity": 1.0,
            },
            {
                "passage_id": 11,
                "paper_id": paper_id,
                "chunk_index": 1,
                "section_title": "3.2 Attention",
                "page_start": 4,
                "page_end": 4,
                "token_count": 200,
                "passage": long_b.strip(),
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
                "similarity": 1.0,
            },
        ]


class _StubLLM:
    def health_check(self) -> dict[str, Any]:
        return {
            "reachable": True,
            "provider": "gemini",
            "base_url": "https://generativelanguage.googleapis.com/v1beta",
            "active_model": "gemini-3-flash-preview",
        }

    def generate_answer(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.1,
        max_tokens: int = 1400,
    ):
        return "It matches queries against keys [S1] without [S7].", "gemini-3-flash-preview"


def test_qa_pipeline_and_api_endpoints(tmp_path) -> None:
    cfg = Settings(
        data_dir=tmp_path / "data",
        papers_dir=tmp_path / "data" / "papers",
        library_inbox_dir=tmp_path / "data" / "library",
        auth_required=False,
    )
    qa = ResearchQAPipeline(
        cfg,
        embedder=_StubQueryEmbedder(),  # type: ignore[arg-type]
        store=_StubVectorStore(),  # type: ignore[arg-type]
        llm_client=_StubLLM(),  # type: ignore[arg-type]
    )
    result = qa.ask("How does attention work?", top_k=3, paper_id=1)
    assert result.verified_citations == ["S1"]
    assert "[S7]" not in result.answer
    assert result.sources[0].cited is True
    assert result.model == "gemini-3-flash-preview"

    app = create_app(cfg)
    stub_store = _StubVectorStore()
    app.state.qa_pipeline.embedder = _StubQueryEmbedder()
    app.state.qa_pipeline.store = stub_store
    app.state.qa_pipeline.llm_client = _StubLLM()
    app.state.ingest_pipeline.store = stub_store

    client = TestClient(app)
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["papers"] == 1
    assert health.json()["llm"]["active_model"] == "gemini-3-flash-preview"

    ret = client.post("/retrieve", json={"question": "What is attention?", "top_k": 3})
    assert ret.status_code == 200
    assert ret.json()[0]["citation_id"] == "S1"

    ask = client.post("/ask", json={"question": "What is attention?", "top_k": 3, "paper_id": 1})
    assert ask.status_code == 200
    body = ask.json()
    assert body["verified_citations"] == ["S1"]
    assert body["sources"][0]["cited"] is True

    # Multi-chat CRUD + persistence
    created = client.post("/chats", json={"title": "New chat"})
    assert created.status_code == 200
    chat_id = created.json()["id"]

    chat_ask = client.post(
        f"/chats/{chat_id}/ask",
        json={"question": "How does attention work?", "top_k": 3, "full_document": True},
    )
    assert chat_ask.status_code == 200
    assert chat_ask.json()["verified_citations"] == ["S1"]

    detail = client.get(f"/chats/{chat_id}")
    assert detail.status_code == 200
    assert detail.json()["title"] == "How does attention work?"
    assert len(detail.json()["messages"]) == 2

    listed = client.get("/chats")
    assert listed.status_code == 200
    assert len(listed.json()) == 1

    del_chat = client.delete(f"/chats/{chat_id}")
    assert del_chat.status_code == 200
    assert client.get(f"/chats/{chat_id}").status_code == 404

    deleted = client.delete("/papers/1")
    assert deleted.status_code == 200
    assert deleted.json()["status"] == "deleted"


def test_ui_server_serves_web_assets() -> None:
    from research_pipeline.ui.server import app as ui_app

    ui_client = TestClient(ui_app)
    home = ui_client.get("/")
    assert home.status_code == 200
    assert "Research Chat" in home.text
    assert ui_client.get("/static/styles.css").status_code == 200
    assert ui_client.get("/static/app.js").status_code == 200


def test_full_document_map_reduce_mode(tmp_path) -> None:
    class _MapReduceLLM:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def generate_answer(
            self,
            system_prompt: str,
            user_prompt: str,
            *,
            temperature: float = 0.1,
            max_tokens: int = 1400,
        ):
            self.calls.append(user_prompt)
            if "Document segment 1 of 2" in user_prompt:
                return "Queries and keys compute dot products [S1].", "gemini-3-flash-preview"
            if "Document segment 2 of 2" in user_prompt:
                return "Multi-head attention runs projections in parallel [S2].", "gemini-3-flash-preview"
            return "### Overview\nAttention uses queries/keys [S1] and parallel heads [S2].", "gemini-3-flash-preview"

    cfg = Settings(
        data_dir=tmp_path / "data",
        papers_dir=tmp_path / "data" / "papers",
        library_inbox_dir=tmp_path / "data" / "library",
        full_doc_batch_tokens=800,
    )
    llm = _MapReduceLLM()
    qa = ResearchQAPipeline(
        cfg,
        embedder=_StubQueryEmbedder(),  # type: ignore[arg-type]
        store=_StubVectorStore(),  # type: ignore[arg-type]
        llm_client=llm,  # type: ignore[arg-type]
    )
    # Force map-reduce with small budget via attribute override for test determinism.
    qa.settings.full_doc_batch_tokens = 300
    result = qa.ask("Summarize the whole paper", paper_id=1, full_document=True)
    assert len(llm.calls) == 3
    assert result.verified_citations == ["S1", "S2"]
    assert all(src.cited for src in result.sources)
    assert "Read full paper" in (result.note or "")
