"""Pydantic request and response schemas for Chanakya Research Commons."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from research_pipeline.models import PaperSource


class RetrieveRequest(BaseModel):
    """Query parameters for semantic passage retrieval (Pipeline B)."""

    question: str = Field(min_length=1, max_length=2000)
    top_k: int | None = Field(default=None, ge=1, le=25)
    source: PaperSource | None = None
    paper_id: int | None = Field(default=None, ge=1)
    compare_paper_ids: list[int] = Field(default_factory=list)
    full_document: bool = False


class AskRequest(RetrieveRequest):
    """Query parameters for intent-routed Q&A across Dual-LLM (Qwen 3.5 + Gemini)."""

    force_rag: bool = False
    provider: Literal["auto", "lm_studio", "gemini"] | None = None


class RetrievedSourceOut(BaseModel):
    """Retrieved passage with verified citation label and paper provenance."""

    citation_id: str
    passage_id: int
    paper_id: int
    title: str
    authors: list[str]
    year: int | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    openalex_id: str | None = None
    source: str
    source_id: str | None = None
    url: str | None = None
    pdf_path: str
    section_title: str | None = None
    page_start: int
    page_end: int
    passage: str
    similarity: float
    cited: bool = False


class AskResponse(BaseModel):
    """Grounded or general-academic answer with verified citations and metadata."""

    question: str
    answer: str
    sources: list[RetrievedSourceOut]
    verified_citations: list[str]
    model: str | None = None
    note: str | None = None
    intent: str | None = None
    provider: str | None = None


class ArxivIngestRequest(BaseModel):
    """Trigger Pipeline A ingestion from arXiv."""

    query: str | None = None
    arxiv_ids: list[str] = Field(default_factory=list)
    max_results: int = Field(default=3, ge=1, le=25)
    force: bool = False

    @model_validator(mode="after")
    def require_query_or_id(self) -> ArxivIngestRequest:
        if not (self.query and self.query.strip()) and not self.arxiv_ids:
            raise ValueError("Provide either `query` or at least one entry in `arxiv_ids`.")
        return self


class OpenAlexIngestRequest(BaseModel):
    """Trigger Pipeline A ingestion from OpenAlex."""

    query: str | None = None
    work_ids: list[str] = Field(default_factory=list)
    max_results: int = Field(default=3, ge=1, le=25)
    force: bool = False

    @model_validator(mode="after")
    def require_query_or_id(self) -> OpenAlexIngestRequest:
        if not (self.query and self.query.strip()) and not self.work_ids:
            raise ValueError("Provide either `query` or at least one entry in `work_ids`.")
        return self


class IngestResultOut(BaseModel):
    """Pipeline A ingestion result serialized for API callers."""

    paper_id: int | None
    title: str
    source: str
    pdf_path: str
    sha256: str
    page_count: int
    section_count: int
    passage_count: int
    skipped: bool = False
    reason: str | None = None


class CreateChatRequest(BaseModel):
    """Create a new persistent conversation thread."""

    title: str = Field(default="New chat", max_length=120)
    paper_id: int | None = Field(default=None, ge=1)


class UpdateChatRequest(BaseModel):
    """Rename a conversation thread or switch its active document."""

    title: str | None = Field(default=None, max_length=120)
    paper_id: int | None = Field(default=None, ge=1)
    clear_paper: bool = False


class ChatAskRequest(AskRequest):
    """Ask inside a saved conversation thread (optionally retrieval-only)."""

    retrieve_only: bool = False
    clear_paper: bool = False


class ChatSummaryOut(BaseModel):
    """Sidebar chat metadata."""

    id: int
    title: str
    paper_id: int | None = None
    message_count: int = 0
    created_at: datetime
    updated_at: datetime


class ChatMessageOut(BaseModel):
    """Saved message inside a chat thread."""

    id: int
    chat_id: int
    role: str
    content: str
    intent: str | None = None
    model: str | None = None
    caption: str | None = None
    sources: list[dict[str, Any]] = Field(default_factory=list)
    verified_citations: list[str] = Field(default_factory=list)
    created_at: datetime


class ChatDetailOut(BaseModel):
    """Full chat thread including messages."""

    id: int
    title: str
    paper_id: int | None = None
    created_at: datetime
    updated_at: datetime
    messages: list[ChatMessageOut] = Field(default_factory=list)


class AuthRegisterRequest(BaseModel):
    """Register a local institutional account in PostgreSQL."""

    email: str = Field(min_length=5, max_length=180)
    password: str = Field(min_length=6, max_length=128)
    full_name: str | None = Field(default=None, max_length=120)
    university_id: str | None = Field(default=None, max_length=64)
    role: str | None = Field(default=None, max_length=32)
    department: str | None = Field(default=None, max_length=64)
    batch_year: int | None = Field(default=None, ge=1990, le=2040)
    bio: str | None = Field(default=None, max_length=500)
    homepage_url: str | None = Field(default=None, max_length=300)
    publications_url: str | None = Field(default=None, max_length=300)
    interests: list[str] = Field(default_factory=list)


class AuthPasswordLoginRequest(BaseModel):
    """Sign in using institutional email and password."""

    email: str = Field(min_length=5, max_length=180)
    password: str = Field(min_length=1, max_length=128)


class UserProfileOut(BaseModel):
    """Institutional researcher profile attached to an authenticated local account."""

    user_id: str
    email: str
    full_name: str
    university_id: str | None = None
    role: str = "student"
    department: str | None = None
    batch_year: int | None = None
    bio: str | None = None
    homepage_url: str | None = None
    publications_url: str | None = None
    avatar_url: str | None = None
    interests: list[str] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)
    privacy_settings: dict[str, Any] = Field(default_factory=dict)
    onboarding_completed: bool = False
    is_blocked: bool = False
    blocked_reason: str | None = None
    blocked_at: datetime | None = None
    member_id: int | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class ProfileUpdateRequest(BaseModel):
    """Editable profile fields (plus optional password update)."""

    full_name: str = Field(min_length=2, max_length=120)
    university_id: str | None = Field(default=None, max_length=64)
    role: str = Field(default="student", max_length=32)
    department: str | None = Field(default=None, max_length=64)
    batch_year: int | None = Field(default=None, ge=1990, le=2040)
    bio: str | None = Field(default=None, max_length=500)
    homepage_url: str | None = Field(default=None, max_length=300)
    publications_url: str | None = Field(default=None, max_length=300)
    interests: list[str] = Field(default_factory=list)
    new_password: str | None = Field(default=None, min_length=6, max_length=128)


class AuthSessionResponse(BaseModel):
    """Authenticated local session + profile payload."""

    message: str | None = None
    access_token: str
    expires_in: int
    email: str
    profile: UserProfileOut


class InterestOut(BaseModel):
    id: int
    slug: str
    name: str
    description: str | None = None
    keywords: list[str] = Field(default_factory=list)
    sort_order: int = 0


class SetInterestsRequest(BaseModel):
    interest_ids: list[int] = Field(default_factory=list)
    interest_slugs: list[str] = Field(default_factory=list)


class CreatePostRequest(BaseModel):
    title: str = Field(min_length=3, max_length=240)
    body: str = Field(min_length=5, max_length=10000)
    department: str = Field(default="CSE", min_length=2, max_length=16)
    tags: list[str] = Field(default_factory=list)
    interest_ids: list[int] = Field(default_factory=list)
    paper_id: int | None = Field(default=None, ge=1)
    link_url: str | None = Field(default=None, max_length=500)


class UpdatePostRequest(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=240)
    body: str | None = Field(default=None, min_length=5, max_length=10000)
    department: str | None = Field(default=None, min_length=2, max_length=16)
    tags: list[str] | None = None
    interest_ids: list[int] | None = None
    link_url: str | None = Field(default=None, max_length=500)


class TopicFollowRequest(BaseModel):
    topic: str = Field(min_length=2, max_length=80)


class CollectionCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)


class CollectionUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)


class SaveLibraryItemRequest(BaseModel):
    paper_id: int | None = Field(default=None, ge=1)
    item_type: Literal["paper", "article", "url", "doi", "arxiv"] = "paper"
    title: str | None = Field(default=None, max_length=300)
    authors: list[str] = Field(default_factory=list)
    abstract: str | None = Field(default=None, max_length=5000)
    source: str = Field(default="university_library", max_length=64)
    source_url: str | None = Field(default=None, max_length=600)
    doi: str | None = Field(default=None, max_length=160)
    arxiv_id: str | None = Field(default=None, max_length=80)
    openalex_id: str | None = Field(default=None, max_length=80)
    department: str | None = Field(default=None, max_length=32)
    published_year: int | None = Field(default=None, ge=1800, le=2100)
    collection_ids: list[int] = Field(default_factory=list)
    private_notes: str = Field(default="", max_length=4000)


class UpdateSavedItemRequest(BaseModel):
    private_notes: str | None = Field(default=None, max_length=4000)
    collection_ids: list[int] | None = None


class AlertReviewRequest(BaseModel):
    status: Literal["open", "investigated", "reviewed_confirmed", "dismissed", "resolved"]
    note: str | None = Field(default=None, max_length=1000)
    moderation_notes: str | None = Field(default=None, max_length=1000)


class CreateCommentRequest(BaseModel):
    body: str = Field(min_length=1, max_length=4000)
    parent_comment_id: int | None = Field(default=None, ge=1)


class HidePostRequest(BaseModel):
    reason: str | None = Field(default="Not interested", max_length=200)


class ReportPostRequest(BaseModel):
    reason: str = Field(min_length=2, max_length=160)
    details: str | None = Field(default=None, max_length=1000)


class ActivityEventRequest(BaseModel):
    action_type: str = Field(min_length=2, max_length=40)
    target_type: str = Field(default="post", min_length=2, max_length=40)
    target_id: str = Field(min_length=1, max_length=120)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ShareDocumentRequest(BaseModel):
    email: str = Field(min_length=5, max_length=180)
    access_level: str = Field(default="read")


class ExtendedProfileUpdateRequest(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    university_id: str | None = Field(default=None, max_length=64)
    department: str | None = Field(default=None, max_length=64)
    batch_year: int | None = Field(default=None, ge=1990, le=2040)
    bio: str | None = Field(default=None, max_length=1000)
    homepage_url: str | None = Field(default=None, max_length=300)
    publications_url: str | None = Field(default=None, max_length=300)
    interests: list[str] | None = None
    skills: list[str] | None = None
    topics: list[str] | None = None
    privacy_settings: dict[str, Any] | None = None
    new_password: str | None = Field(default=None, min_length=6, max_length=128)
    role: str | None = Field(default=None, max_length=32)


class PublicationCreateRequest(BaseModel):
    title: str = Field(min_length=2, max_length=360)
    authors: list[str] = Field(default_factory=list)
    venue: str | None = Field(default=None, max_length=180)
    published_year: int | None = Field(default=None, ge=1800, le=2100)
    doi: str | None = Field(default=None, max_length=160)
    arxiv_id: str | None = Field(default=None, max_length=80)
    url: str | None = Field(default=None, max_length=500)
    paper_id: int | None = Field(default=None, ge=1)


class FriendRequestCreate(BaseModel):
    message: str | None = Field(default=None, max_length=300)


class ConversationCreateRequest(BaseModel):
    target_user_id: str = Field(min_length=1, max_length=120)


class DirectMessageCreateRequest(BaseModel):
    body: str = Field(default="", max_length=5000)
    content_type: Literal["text", "paper", "external_paper", "post", "profile", "link", "document"] = "text"
    shared_payload: dict[str, Any] = Field(default_factory=dict)
    client_msg_id: str | None = Field(default=None, max_length=120)


class ConversationStateRequest(BaseModel):
    archived: bool | None = None


class GroupCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=140)
    description: str = Field(default="", max_length=2000)
    topics: list[str] = Field(default_factory=list)
    department: str | None = Field(default=None, max_length=32)
    visibility: Literal["public", "private"] = "public"


class GroupUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=140)
    description: str | None = Field(default=None, max_length=2000)
    topics: list[str] | None = None
    department: str | None = Field(default=None, max_length=32)
    visibility: Literal["public", "private"] | None = None


class GroupJoinRequestCreate(BaseModel):
    note: str | None = Field(default=None, max_length=300)


class GroupInviteRequest(BaseModel):
    user_id: str = Field(min_length=1, max_length=120)


class GroupMemberRoleRequest(BaseModel):
    role: Literal["admin", "member"]


class GroupTransferRequest(BaseModel):
    new_owner_user_id: str = Field(min_length=1, max_length=120)


class GroupMessageCreateRequest(BaseModel):
    body: str = Field(default="", max_length=5000)
    content_type: Literal["text", "paper", "external_paper", "post", "profile", "link", "document"] = "text"
    shared_payload: dict[str, Any] = Field(default_factory=dict)
    client_msg_id: str | None = Field(default=None, max_length=120)
    parent_message_id: int | None = Field(default=None, ge=1)


class ShareCreateRequest(BaseModel):
    content_type: Literal["paper", "external_paper", "post", "profile", "link", "document"]
    content_id: str | None = Field(default=None, max_length=160)
    target_type: Literal["friend", "conversation", "group", "group_discussion", "copy_link"]
    recipient_user_ids: list[str] = Field(default_factory=list)
    conversation_id: int | None = Field(default=None, ge=1)
    group_id: int | None = Field(default=None, ge=1)
    note: str | None = Field(default=None, max_length=500)
    payload: dict[str, Any] = Field(default_factory=dict)


class SaveExternalPaperRequest(BaseModel):
    title: str = Field(min_length=2, max_length=400)
    authors: list[str] = Field(default_factory=list)
    abstract: str | None = Field(default=None, max_length=8000)
    source: str = Field(default="openalex", max_length=64)
    source_url: str | None = Field(default=None, max_length=600)
    open_access_pdf_url: str | None = Field(default=None, max_length=600)
    doi: str | None = Field(default=None, max_length=160)
    arxiv_id: str | None = Field(default=None, max_length=80)
    openalex_id: str | None = Field(default=None, max_length=80)
    semantic_scholar_id: str | None = Field(default=None, max_length=80)
    venue: str | None = Field(default=None, max_length=200)
    department: str | None = Field(default=None, max_length=32)
    published_year: int | None = Field(default=None, ge=1800, le=2100)
    collection_ids: list[int] = Field(default_factory=list)
    private_notes: str = Field(default="", max_length=4000)
    download_pdf: bool = False
