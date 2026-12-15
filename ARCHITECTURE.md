# Research Commons for XYZ University — System Architecture & Technical Blueprint

**Research Commons for XYZ University** is a full-stack academic research, collaboration, PDF library, federated search, social networking, RAG-powered AI assistant, and institutional analytics platform built for **XYZ University** (`@xyzuniversity.edu.in`). It runs cleanly on local infrastructure using **Docker Compose**, **PostgreSQL 16 + `pgvector`**, **DuckDB + Apache Parquet**, **FastAPI**, **React 18 + Vite 6**, and a **Dual-LLM routing engine** (local **Qwen 3.5-4B** via LM Studio + **Google Gemini API**).

---

## 1. High-Level System Architecture

The platform integrates five core tiers:

1. **Presentation Layer (React 18 + Vite 6 SPA + ASGI Reverse Proxy `:8501` & Schema Explorer `:8502`):**
   - **Regular User Workspace:** Calm minimal `58px` top header (with brand crest, global Quick Search bar, Notifications Bell, AI status launcher, user avatar pill, sign-out) paired with a grouped `230px` left workspace sidebar (`Discover`, `Knowledge & AI`, `Connect`, `Account`) across `Home`, `Research Feed`, `Unified Search`, `Research Trends`, `Paper Library`, `AI Assistant`, `Researchers`, `Friends Zone`, `Messages`, `Research Groups`, `My Profile`, and `Settings`.
   - **Dedicated Admin Console (`AdminDashboardShell`):** Isolated `10`-section institutional portal (`Institutional Overview`, `Department Analytics`, `Research Trends`, `Collaboration Network`, `Research Paper Analytics`, `Member Management`, `Monitoring & Alerts`, `Data Pipeline Health`, `Evaluation & Benchmarks`, `Admin Settings`) plus `DB Explorer` on `:8502`.
2. **Application & Real-Time API Layer (`api` container `:8001`):** Serves **`171` HTTP + `1` WebSocket (`/ws/realtime`) = `172` live routes** across `main.py` (`27`), `commons.py` (`47`), `documents.py` (`14`), `mining_and_analytics.py` (`26`, with `20` strictly gated by `resolve_admin_user`), and `social_and_messaging.py` (`57` HTTP + `1` WS).
3. **Data Mining & Lakehouse Analytics Engines (`mining/` & `analytics/`):** Runs `UnifiedSearchService`, `ExternalSearchService` (`OpenAlex`, `arXiv`, `Semantic Scholar`, `11` RSS feeds), `MinHashLSH` deduplication, blocked Author Entity Resolution, `NetworkX` Citation PageRank, `mlxtend` FP-Growth + Item-CF co-save recommendations, 90%-trimmed Z-score trend spike detection, explainable monitoring alerts, and DuckDB Parquet OLAP paired with PostgreSQL Star Schema queries.
4. **Pipeline A (Ingestion) & Pipeline B (RAG Assistant):**
   - **Pipeline A (`pipeline.py`):** Extracts dual-column PDFs with **PyMuPDF + Tesseract OCR (`200 DPI`)** fallback, creates overlapping section-aware chunks (`380/64/45` tokens), generates `384`-d normalized vectors via `BAAI/bge-small-en-v1.5`, and persists atomically to PostgreSQL + `pgvector`.
   - **Pipeline B (`rag/qa_pipeline.py`):** Classifies every turn across `13` intents, performs ACL-scoped hybrid retrieval (`0.82*cosine + 0.12*fts + 0.10*title`), routes dynamically across **LM Studio (`qwen3.5-4b`)** and **Gemini (`gemini-3-flash-preview` + fallback chain)** with Map-Reduce for long documents, and strips ungrounded `[S#]` citations (`verify_and_clean_citations`).
5. **Persistence Tier (`pgvector` `:5434` + Mounted Storage `./data`):** Manages **`62` base tables**, **`4` Star Schema views** (`dim_department`, `dim_member`, `dim_paper`, `fact_research_activity`), **`153` indexes**, Alembic migrations `0001`–`0005`, Bronze raw dumps (`data/raw/`), PDF library (`data/library/`, `data/papers/`), user media (`data/uploads/`), and Gold **11-table Parquet + JSONL lakehouse (`data/commons/`, `5.73x` compression)**.

```mermaid
flowchart TB
    Browser["Web Browser (React 18 + Vite 6 SPA)"]
    UIProxy["UI Server (Uvicorn Proxy :8501)"]
    DBExp["DB Explorer (:8502 · Read-Only + Redacted)"]
    API["FastAPI Backend (:8001 · 171 HTTP + 1 WS)"]
    Auth["Local Auth & RBAC (scrypt + SHA-256 + 403 Guards)"]
    Feed["Adaptive Personalized Feed + Co-Save CF"]
    Mining["F5–F7 Mining (MinHash+LSH · Entities · PageRank · Z-Score Spikes)"]
    PipeA["Pipeline A (PyMuPDF + OCR -> 380-tok Chunker -> 384-d BGE)"]
    PipeB["Pipeline B (13-Intent Router -> Hybrid RAG -> Verify [S#])"]
    Router["AIProviderRouter (Auto / Gemini / Qwen 3.5-4B)"]
    PG[("PostgreSQL 16 + pgvector (:5434)<br/>62 Tables · 4 Star Schema Views · 153 Indexes")]
    Duck["DuckDB In-Memory OLAP"]
    FS[("Gold Parquet + JSONL (data/commons/)<br/>PDFs & Raw Dumps (data/library, raw, papers)")]
    LMS["LM Studio (host.docker.internal:1234/v1)"]
    Gem["Google Gemini API (gemini-3-flash-preview)"]
    Ext["OpenAlex · arXiv · Semantic Scholar · 11 RSS Feeds"]

    Browser -->|HTTP / WS| UIProxy
    Browser -->|"Schema & FK ERD"| DBExp
    UIProxy -->|"/api/* & /api/ws/*"| API
    DBExp -->|"SELECT/WITH Only"| PG
    API --> Auth
    API --> Feed
    API --> Mining
    API --> PipeA
    API --> PipeB
    Auth --> PG
    Feed --> PG
    Mining --> PG
    Mining --> Duck
    Duck -.-> FS
    PipeA --> PG
    PipeA --> FS
    PipeB --> PG
    PipeB --> Router
    Router -->|Compact / General| LMS
    Router -->|Heavy / Map-Reduce / Fallback| Gem
    Ext -->|Harvest & Live Fan-Out| Mining
    Ext -->|Bronze + Silver Storage| FS
```

---

## 2. Container Topology & Deployment (`docker-compose.yml`)

| Service | Container Name | Image / Build | Port Mapping | Role |
| :--- | :--- | :--- | :--- | :--- |
| `pgvector` | `research_knowledge_db` | `pgvector/pgvector:pg16` | `5434 -> 5432` | Core OLTP + vector DB (`62` tables, `4` views, `153` indexes), healthchecked via `pg_isready` |
| `api` | `research_knowledge_api` | `Dockerfile` (`python:3.12-slim`) | `8001 -> 8001` | FastAPI backend with CPU PyTorch, `sentence-transformers`, `pymupdf`, `tesseract-ocr`, `duckdb`, `mlxtend`, `datasketch`, `networkx`, `alembic` |
| `ui` | `research_knowledge_ui` | `Dockerfile` | `8501 -> 8501` | Serves built `frontend/dist` (with fallback to `ui/web`) and proxies `/api/*` HTTP + `/api/ws/*` WebSockets to `http://api:8001` |
| `db_explorer` | `research_knowledge_db_explorer` | `Dockerfile` | `8502 -> 8502` | Standalone PK/FK schema visualizer & `validate_readonly_sql` query console with secret column redaction |
| `pipeline` | On-demand CLI profile (`cli`) | `Dockerfile` | — | CLI (`research-pipeline`) & batch collection/mining/evaluation runner sharing `./data` & `hf_cache` |

---

## 3. Repository & Codebase Structure

```text
BRO/
├── Dockerfile & docker-compose.yml      # Python 3.12 + CPU PyTorch + Tesseract OCR + 5-service stack
├── pyproject.toml                       # Python packages, pytest config & `research-pipeline` CLI
├── alembic.ini & alembic/versions/      # Schema revisions 0001 through 0005
├── db/init.sql                          # Base pgvector DDL bootstrap
├── data/                                # raw/ (Bronze), library/ & papers/ (PDFs), commons/ (Gold Parquet/JSONL), uploads/
├── frontend/
│   ├── index.html, package.json, vite.config.js, public/favicon.png
│   └── src/
│       ├── main.jsx, App.jsx, api.js, styles.css, utils/
│       ├── assets/                      # xyz-university-logo.png, xyz-university-crest.png, robot-assistant.jpg
│       └── components/                  # 20 user/shared views + 10 admin/* dashboard views
├── src/research_pipeline/
│   ├── config.py, models.py, pipeline.py, cli.py
│   ├── analytics/                       # warehouse.py (DuckDB + Star Schema + drill-down) & admin_intelligence.py
│   ├── api/                             # main.py, deps.py, realtime.py, schemas.py & 4 routers/
│   ├── auth/                            # email_parser.py (@xyzuniversity.edu.in) & local_auth.py (scrypt + SHA-256)
│   ├── collection/                      # departments.py, scholarly.py, rss_feeds.py, synthetic_commons.py, lakehouse.py, runner.py
│   ├── db/                              # models.py & seed_interests.py
│   ├── extraction/, chunking/, embedding/
│   ├── evaluation/benchmark.py
│   ├── mining/                          # unified_search.py, external_search.py, dedup_and_entities.py, citation_graph.py, recommendations.py, trends_and_monitoring.py
│   ├── rag/                             # intent.py, context.py, lm_studio.py, gemini_client.py, qa_pipeline.py
│   ├── sources/                         # arxiv.py, openalex.py, local_library.py, base.py
│   ├── storage/                         # postgres_store.py, commons_store.py, social_store.py
│   └── ui/                              # server.py (:8501), db_explorer.py (:8502), web/ fallback
└── tests/                               # 12 test modules covering all 39 automated checks
```

---

## 4. Database Schema Architecture (`62` Tables + `4` Views)

Managed cleanly across Alembic revisions **`0001_commons_schema`** through **`0005_admin_audit_and_monitoring`**:

```mermaid
erDiagram
    user_profiles ||--o{ user_sessions : "authenticates"
    user_profiles ||--o| university_members : "links user_id"
    user_profiles ||--o{ user_interests : "selects"
    user_profiles ||--o{ friendships : "connects"
    user_profiles ||--o{ messages : "exchanges DMs"
    groups ||--o{ group_members : "contains"
    groups ||--o{ group_messages : "hosts chat"
    papers ||--o{ passages : "384-d HNSW + FTS"
    papers ||--o{ document_pages : "OCR/page text"
    papers ||--o{ document_access : "ACL grants"
    papers ||--o{ paper_citations : "cites / cited by"
    university_members ||--o{ library_saves : "co-save baskets"
    university_members ||--o{ university_posts : "authors"
    university_posts ||--o{ university_comments : "threaded replies"
    university_posts ||--o{ post_votes : "upvotes"
    admin_audit_logs }o--|| user_profiles : "records admin actions"
```

1. **Identity, Auth & Governance:** `user_profiles`, `user_sessions`, `user_blocks`, `admin_audit_logs`, `evaluation_runs`.
2. **Documents, RAG & Access Control:** `papers`, `passages`, `document_pages`, `document_access`, `library_collections`, `collection_items`, `chats`, `chat_messages`, `alembic_version`.
3. **Campus Commons & Feed Learning:** `university_members`, `university_library_items`, `university_posts`, `university_comments`, `library_saves`, `member_follows`, `interests`, `user_interests`, `post_interests`, `user_followed_topics`, `user_interest_scores`, `recommendation_settings`, `feed_impressions`, `post_votes`, `saved_posts`, `post_views`, `hidden_posts`, `post_reports`, `user_activity`, `user_publications`, `user_saved_items`, `activity_events`.
4. **Data Mining & Monitoring:** `external_catalog_records`, `external_search_cache`, `rss_articles`, `paper_citations`, `author_mentions`, `author_entities`, `dedup_clusters`, `dedup_record_links`, `paper_graph_metrics`, `paper_cosave_associations`, `trend_snapshots`, `monitoring_alerts`, `user_search_history`.
5. **Social, Groups & Messaging:** `friend_requests`, `friendships`, `conversations`, `conversation_participants`, `messages`, `message_attachments`, `groups`, `group_members`, `group_invitations`, `group_join_requests`, `group_messages`, `content_shares`, `notifications`.
6. **Star Schema Views (`4`):** `dim_department`, `dim_member`, `dim_paper`, `fact_research_activity`.

---

## 5. Authentication, Personalization, Mining & Dual-LLM Highlights

- **Strict Institutional Auth & Isolation (`auth/` & `api/deps.py`):** `@xyzuniversity.edu.in` validation + heuristic parser (`hello.eai24@xyzuniversity.edu.in`), salted `scrypt` hashes, SHA-256 bearer sessions, `is_blocked` rejection (`HTTP 403`), `resolve_admin_user()` (`HTTP 403` across all `20` admin endpoints), and SQL-enforced private document isolation.
- **Pipeline A & Pipeline B:** Two-column PyMuPDF + `200 DPI` Tesseract OCR $\rightarrow$ `380/64/45` chunking $\rightarrow$ `BAAI/bge-small-en-v1.5` (`384`-d) $\rightarrow$ `13`-intent router + hybrid vector/FTS retrieval (`0.82*vec + 0.12*fts + 0.10*title`) $\rightarrow$ `AIProviderRouter` (`LM Studio qwen3.5-4b` + `Gemini gemini-3-flash-preview` + Map-Reduce) $\rightarrow$ `[S#]` citation cleanup.
- **Complete F1–F9 Status:** All nine required DMW subsystems (**F1** Auth/Profiles, **F2** Adaptive Feed, **F3** Library/Collections/OCR/ACLs, **F4** Lakehouse/Parquet ETL, **F5** 4-Panel Unified Search/MinHash+LSH/Entities/PageRank, **F6** FP-Growth/Item-CF Recommendations, **F7** Z-Score Trend Spikes & Explainable Alerts, **F8** Intent Dual-LLM Assistant, **F9** 10-Section Admin Dashboard + 4-Level Hierarchical Drill-Down) plus Real-Time Messaging/Groups (`/ws/realtime`) and DB Explorer (`:8502`) are implemented and verified (`39 passed` across `12` test files).
