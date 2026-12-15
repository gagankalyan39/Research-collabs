"""FastAPI application unifying Chanakya Research Commons: Auth, Feed, Library, and Conversational RAG."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import asdict
from typing import Any
import uuid

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware

from research_pipeline.api.deps import resolve_user
from research_pipeline.api.realtime import RealtimeConnectionManager
from research_pipeline.api.routers import (
    commons_router,
    documents_router,
    mining_analytics_router,
    social_messaging_router,
)
from research_pipeline.api.schemas import (
    AskRequest,
    AskResponse,
    AuthPasswordLoginRequest,
    AuthRegisterRequest,
    AuthSessionResponse,
    ChatAskRequest,
    ChatDetailOut,
    ChatSummaryOut,
    CreateChatRequest,
    ProfileUpdateRequest,
    RetrievedSourceOut,
    RetrieveRequest,
    UpdateChatRequest,
    UserProfileOut,
)
from research_pipeline.auth import (
    generate_session_token,
    hash_password,
    hash_session_token,
    normalize_and_validate_email,
    parse_university_email,
    verify_password,
)
from research_pipeline.config import Settings
from research_pipeline.pipeline import ResearchIngestionPipeline
from research_pipeline.rag import ResearchQAPipeline
from research_pipeline.storage.commons_store import CommonsRepository
from research_pipeline.storage.social_store import SocialRepository


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the Chanakya Research Commons FastAPI application."""
    cfg = settings or Settings()
    ingest_pipe = ResearchIngestionPipeline(cfg)
    qa_pipe = ResearchQAPipeline(
        cfg,
        embedder=ingest_pipe.embedder,
        store=ingest_pipe.store,
    )
    commons_repo = CommonsRepository(ingest_pipe.store)
    social_repo = SocialRepository(ingest_pipe.store)
    realtime_manager = RealtimeConnectionManager()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        ingest_pipe.init_storage()
        realtime_manager.bind_loop(asyncio.get_running_loop())
        yield

    api = FastAPI(
        title="Research Commons for XYZ University API",
        version="0.4.0",
        description=(
            "Personalized academic research platform with local PostgreSQL + pgvector, "
            "external scholarly search, social collaboration, messaging, and dual-engine RAG."
        ),
        lifespan=lifespan,
    )
    api.state.settings = cfg
    api.state.ingest_pipeline = ingest_pipe
    api.state.qa_pipeline = qa_pipe
    api.state.commons_repo = commons_repo
    api.state.social_repo = social_repo
    api.state.realtime_manager = realtime_manager

    api.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH"],
        allow_headers=["*"],
    )

    api.include_router(commons_router)
    api.include_router(documents_router)
    api.include_router(mining_analytics_router)
    api.include_router(social_messaging_router)

    def _issue_session(user_id: str) -> tuple[str, int]:
        raw_token, token_hash = generate_session_token()
        ingest_pipe.store.create_session(user_id, token_hash, ttl_days=cfg.session_ttl_days)
        return raw_token, cfg.session_ttl_days * 86400

    # ── Core Health & Commons Stats ───────────────────────────────────────────

    @api.get("/")
    def root() -> dict[str, str]:
        return {
            "name": "Research Commons for XYZ University API",
            "docs": "/docs",
            "health": "/health",
        }

    @api.get("/health")
    def health() -> dict[str, Any]:
        try:
            stats = ingest_pipe.store.get_stats()
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"PostgreSQL unavailable: {exc}") from exc

        return {
            "status": "ok",
            "database": "connected",
            "papers": stats["paper_count"],
            "passages": stats["passage_count"],
            "by_source": stats["by_source"],
            "llm": qa_pipe.llm_client.health_check(),
        }

    @api.get("/commons/stats")
    def commons_stats() -> dict[str, Any]:
        """Return counts for library papers, citations, RSS articles, members, posts, and events."""
        return ingest_pipe.store.get_commons_stats()

    # ── Authentication & Institutional Profiles ───────────────────────────────

    @api.get("/auth/status")
    def auth_status() -> dict[str, Any]:
        return {
            "configured": True,
            "provider": "local_postgres",
            "required_domain": cfg.allowed_email_domain,
            "auth_required": cfg.auth_required,
            "methods": ["password"],
        }

    @api.get("/auth/parse-email")
    def parse_email_preview(email: str) -> dict[str, Any]:
        try:
            return parse_university_email(
                email,
                required_domain=cfg.allowed_email_domain,
                strict_domain=False,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @api.post("/auth/register", response_model=AuthSessionResponse)
    def auth_register(request: AuthRegisterRequest) -> AuthSessionResponse:
        try:
            email = normalize_and_validate_email(
                request.email,
                required_domain=cfg.allowed_email_domain,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        parsed = parse_university_email(email, required_domain=cfg.allowed_email_domain)
        metadata = {
            "full_name": (request.full_name or "").strip() or parsed["full_name"],
            "university_id": (request.university_id or "").strip() or parsed["university_id"],
            "role": (request.role or "").strip() or parsed["role"],
            "department": (request.department or "").strip() or parsed["department"],
            "batch_year": request.batch_year if request.batch_year is not None else parsed["batch_year"],
            "bio": (request.bio or "").strip() or None,
            "homepage_url": (request.homepage_url or "").strip() or None,
            "publications_url": (request.publications_url or "").strip() or None,
            "interests": [str(x).strip() for x in request.interests if str(x).strip()],
        }

        try:
            profile = ingest_pipe.store.create_local_user(
                user_id=str(uuid.uuid4()),
                email=email,
                password_hash=hash_password(request.password),
                **metadata,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        access_token, expires_in = _issue_session(str(profile["user_id"]))
        return AuthSessionResponse(
            message="Account created in local PostgreSQL and signed in.",
            access_token=access_token,
            expires_in=expires_in,
            email=email,
            profile=UserProfileOut(**profile),
        )

    @api.post("/auth/login", response_model=AuthSessionResponse)
    @api.post("/auth/login/password", response_model=AuthSessionResponse)
    def auth_login_password(request: AuthPasswordLoginRequest) -> AuthSessionResponse:
        try:
            email = normalize_and_validate_email(
                request.email,
                required_domain=cfg.allowed_email_domain,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        user_row = ingest_pipe.store.get_user_auth_by_email(email)
        if not user_row or not verify_password(request.password, user_row.get("password_hash")):
            raise HTTPException(status_code=401, detail="Invalid institutional email or password.")
        if bool(user_row.get("is_blocked")):
            reason = str(user_row.get("blocked_reason") or "").strip()
            msg = "Your institutional account has been suspended by an administrator."
            if reason:
                msg = f"{msg} Reason: {reason}"
            raise HTTPException(status_code=403, detail=msg)

        access_token, expires_in = _issue_session(str(user_row["user_id"]))
        public_profile = {k: v for k, v in user_row.items() if k != "password_hash"}
        return AuthSessionResponse(
            access_token=access_token,
            expires_in=expires_in,
            email=email,
            profile=UserProfileOut(**public_profile),
        )

    @api.post("/auth/logout")
    def auth_logout(request: Request) -> dict[str, str]:
        _, user = resolve_user(request, required=False)
        header = request.headers.get("authorization") or ""
        if header.lower().startswith("bearer "):
            tok = header[7:].strip()
            if tok:
                ingest_pipe.store.delete_session(hash_session_token(tok))
        return {"status": "signed_out"}

    @api.get("/auth/me", response_model=UserProfileOut)
    @api.get("/auth/profile", response_model=UserProfileOut)
    def get_profile(request: Request) -> UserProfileOut:
        _, user = resolve_user(request, required=True)
        assert user is not None
        return UserProfileOut(**user["profile"])

    @api.put("/auth/me", response_model=UserProfileOut)
    @api.put("/auth/profile", response_model=UserProfileOut)
    def update_profile(request: Request, body: ProfileUpdateRequest) -> UserProfileOut:
        _, user = resolve_user(request, required=True)
        assert user is not None

        current_role = str((user.get("profile") or {}).get("role") or "student").strip().lower()
        requested_role = (body.role or current_role).strip().lower()
        if requested_role != current_role and current_role != "admin":
            raise HTTPException(
                status_code=403,
                detail="Ordinary users cannot alter or elevate their institutional role.",
            )
        effective_role = requested_role if current_role == "admin" else current_role

        clean_interests = [str(x).strip() for x in body.interests if str(x).strip()]
        saved = ingest_pipe.store.upsert_user_profile(
            user_id=str(user["id"]),
            email=str(user["email"]),
            full_name=body.full_name.strip(),
            university_id=(body.university_id or "").strip() or None,
            role=effective_role,
            department=(body.department or "").strip() or None,
            batch_year=body.batch_year,
            bio=(body.bio or "").strip() or None,
            homepage_url=(body.homepage_url or "").strip() or None,
            publications_url=(body.publications_url or "").strip() or None,
            interests=clean_interests,
            password_hash=hash_password(body.new_password) if body.new_password else None,
        )
        if clean_interests:
            try:
                synced = commons_repo.set_user_interests(
                    str(user["id"]),
                    interest_slugs=[s.lower() for s in clean_interests],
                    mark_onboarding_complete=bool(saved.get("onboarding_completed")),
                )
                saved["interests"] = [str(x["name"]) for x in synced.get("interests") or []]
            except ValueError:
                pass
        return UserProfileOut(**saved)

    # ── Retrieval & Intent-Routed Question Answering ──────────────────────────

    @api.post("/retrieve", response_model=list[RetrievedSourceOut])
    def retrieve_passages(request: Request, body: RetrieveRequest) -> list[RetrievedSourceOut]:
        _, user = resolve_user(request, required=False)
        uid = str(user["id"]) if user else None
        try:
            hits = qa_pipe.retrieve(
                body.question,
                top_k=body.top_k,
                source_filter=body.source,
                paper_id=body.paper_id,
                full_document=body.full_document,
                authorized_user_id=uid,
                compare_paper_ids=body.compare_paper_ids or None,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Retrieval failed: {exc}") from exc
        return [RetrievedSourceOut(**asdict(hit)) for hit in hits]

    @api.post("/ask", response_model=AskResponse)
    def ask_question(request: Request, body: AskRequest) -> AskResponse:
        _, user = resolve_user(request, required=False)
        uid = str(user["id"]) if user else None
        try:
            result = qa_pipe.ask(
                body.question,
                top_k=body.top_k,
                source_filter=body.source,
                paper_id=body.paper_id,
                full_document=body.full_document,
                authorized_user_id=uid,
                compare_paper_ids=body.compare_paper_ids or None,
                force_rag=body.force_rag,
                provider=body.provider,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Question answering failed: {exc}") from exc

        return AskResponse(
            question=result.question,
            answer=result.answer,
            sources=[RetrievedSourceOut(**asdict(s)) for s in result.sources],
            verified_citations=result.verified_citations,
            model=result.model,
            note=result.note,
            intent=result.intent,
            provider=result.provider,
        )

    # ── Conversation Threads & AI Assistant Memory ────────────────────────────

    @api.get("/chat/conversations", response_model=list[ChatSummaryOut])
    @api.get("/chats", response_model=list[ChatSummaryOut])
    def list_chats(request: Request, limit: int = 50) -> list[dict[str, Any]]:
        _, user = resolve_user(request, required=False)
        uid = str(user["id"]) if user else None
        return ingest_pipe.store.list_chats(limit=max(1, min(limit, 200)), user_id=uid)

    @api.post("/chat/conversations", response_model=ChatSummaryOut)
    @api.post("/chats", response_model=ChatSummaryOut)
    def create_chat(request: Request, body: CreateChatRequest | None = None) -> dict[str, Any]:
        _, user = resolve_user(request, required=False)
        uid = str(user["id"]) if user else None
        req = body or CreateChatRequest()
        if req.paper_id is not None and hasattr(ingest_pipe.store, "user_can_access_document"):
            if not ingest_pipe.store.user_can_access_document(req.paper_id, uid):
                raise HTTPException(status_code=403, detail="You do not have access to that document.")
        return ingest_pipe.store.create_chat(title=req.title, paper_id=req.paper_id, user_id=uid)

    @api.get("/chat/conversations/{chat_id}", response_model=ChatDetailOut)
    @api.get("/chats/{chat_id}", response_model=ChatDetailOut)
    def get_chat(request: Request, chat_id: int) -> dict[str, Any]:
        _, user = resolve_user(request, required=False)
        uid = str(user["id"]) if user else None
        chat = ingest_pipe.store.get_chat(chat_id, user_id=uid)
        if not chat:
            raise HTTPException(status_code=404, detail=f"Chat {chat_id} not found.")
        return chat

    @api.put("/chat/conversations/{chat_id}", response_model=ChatSummaryOut)
    @api.put("/chats/{chat_id}", response_model=ChatSummaryOut)
    def update_chat(request: Request, chat_id: int, body: UpdateChatRequest) -> dict[str, Any]:
        _, user = resolve_user(request, required=False)
        uid = str(user["id"]) if user else None
        if body.paper_id is not None and hasattr(ingest_pipe.store, "user_can_access_document"):
            if not ingest_pipe.store.user_can_access_document(body.paper_id, uid):
                raise HTTPException(status_code=403, detail="You do not have access to that document.")
        updated = ingest_pipe.store.update_chat(
            chat_id,
            user_id=uid,
            title=body.title,
            paper_id=body.paper_id,
            clear_paper=body.clear_paper,
        )
        if not updated:
            raise HTTPException(status_code=404, detail=f"Chat {chat_id} not found.")
        updated["message_count"] = len((ingest_pipe.store.get_chat(chat_id, user_id=uid) or {}).get("messages", []))
        return updated

    @api.delete("/chat/conversations/{chat_id}")
    @api.delete("/chats/{chat_id}")
    def delete_chat(request: Request, chat_id: int) -> dict[str, Any]:
        _, user = resolve_user(request, required=False)
        uid = str(user["id"]) if user else None
        if not ingest_pipe.store.delete_chat(chat_id, user_id=uid):
            raise HTTPException(status_code=404, detail=f"Chat {chat_id} not found.")
        return {"status": "deleted", "chat_id": chat_id}

    @api.post("/chat/conversations/{chat_id}/messages", response_model=AskResponse)
    @api.post("/chats/{chat_id}/ask", response_model=AskResponse)
    def ask_in_chat(chat_id: int, request: Request, body: ChatAskRequest) -> AskResponse:
        _, user = resolve_user(request, required=False)
        uid = str(user["id"]) if user else None
        chat = ingest_pipe.store.get_chat(chat_id, user_id=uid)
        if not chat:
            raise HTTPException(status_code=404, detail=f"Chat {chat_id} not found.")

        question = body.question.strip()
        if not question:
            raise HTTPException(status_code=422, detail="Question must not be empty.")

        active_paper_id = (
            None
            if body.clear_paper
            else (body.paper_id if body.paper_id is not None else chat.get("paper_id"))
        )
        recent_history = list(chat.get("messages") or [])

        if body.retrieve_only:
            try:
                hits = qa_pipe.retrieve(
                    question,
                    top_k=body.top_k,
                    source_filter=body.source,
                    paper_id=active_paper_id,
                    full_document=body.full_document,
                    authorized_user_id=uid,
                    compare_paper_ids=body.compare_paper_ids or None,
                )
            except PermissionError as exc:
                raise HTTPException(status_code=403, detail=str(exc)) from exc
            except Exception as exc:
                raise HTTPException(status_code=500, detail=f"Retrieval failed: {exc}") from exc
            sources_dicts = [asdict(h) for h in hits]
            answer = (
                f"Found **{len(hits)}** passage(s) in your accessible library."
                if hits
                else "No matching passages found yet. Try adding papers first."
            )
            caption = "Retrieval-only mode"
            verified: list[str] = []
            model_used = None
            intent_used = "retrieval_only"
            provider_used = None
            note = caption
        else:
            try:
                result = qa_pipe.ask(
                    question,
                    top_k=body.top_k,
                    source_filter=body.source,
                    paper_id=active_paper_id,
                    full_document=body.full_document,
                    authorized_user_id=uid,
                    history=recent_history,
                    compare_paper_ids=body.compare_paper_ids or None,
                    force_rag=body.force_rag,
                    provider=body.provider,
                )
            except PermissionError as exc:
                raise HTTPException(status_code=403, detail=str(exc)) from exc
            except RuntimeError as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
            except Exception as exc:
                raise HTTPException(status_code=500, detail=f"Question answering failed: {exc}") from exc

            sources_dicts = [asdict(s) for s in result.sources]
            answer = result.answer
            verified = result.verified_citations
            model_used = result.model
            intent_used = result.intent
            provider_used = result.provider
            note = result.note
            caption = f"{model_used} ({intent_used})" if model_used else (intent_used or "Assistant")

        try:
            ingest_pipe.store.append_chat_turn(
                chat_id,
                question=question,
                answer=answer,
                model=model_used,
                caption=caption,
                sources=sources_dicts,
                verified_citations=verified,
                paper_id=active_paper_id,
                intent=intent_used,
            )
        except TypeError:
            ingest_pipe.store.append_chat_turn(
                chat_id,
                question=question,
                answer=answer,
                model=model_used,
                caption=caption,
                sources=sources_dicts,
                verified_citations=verified,
                paper_id=active_paper_id,
            )

        return AskResponse(
            question=question,
            answer=answer,
            sources=[RetrievedSourceOut(**s) for s in sources_dicts],
            verified_citations=verified,
            model=model_used,
            note=note,
            intent=intent_used,
            provider=provider_used,
        )

    return api


app = create_app()
