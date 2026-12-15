# Complete Technical Architecture, Connections & Evaluation Report — Research Commons for XYZ University

**Course:** Data Mining and Warehousing (DMW) · XYZ University (domain configurable via `.env`)  
**Submission / Verification Date:** November 28, 2026  
**System Version:** `0.4.0` (`research-knowledge-pipeline` `0.1.0` / React UI `0.3.0`) · **Schema Revision:** Alembic `0005_admin_audit_and_monitoring`  

---

## Executive Summary

**Research Commons for XYZ University** is a full-stack institutional research discovery platform, federated academic search engine, campus social network, real-time messaging hub, context-aware dual-LLM Retrieval-Augmented Generation (RAG) assistant, and analytical data lakehouse designed for **XYZ University** (auth domain `@xyzuniversity.edu.in` configurable in `.env`). Built directly for the **Data Mining and Warehousing (DMW)** course project, it satisfies all nine required subsystems (**F1–F9**) alongside live external scholarly integration, collaborative research groups, WebSocket messaging, and an isolated PostgreSQL Schema & PK/FK Explorer.

All operational, vector, citation graph, social, messaging, and governance state lives locally in **PostgreSQL 16 + `pgvector`** (`62` base tables, `4` Star Schema analytical views, `153` indexes), paired with a **Medallion Data Lakehouse** serialized to **JSONL** and **Apache Parquet** (`5.73x` aggregate compression) and queried through **DuckDB** vectorized in-memory OLAP scans. Intelligent workloads span **Two-Column PyMuPDF + Tesseract OCR Extraction**, **384-d `BAAI/bge-small-en-v1.5` HNSW Semantic Retrieval**, **Cold-Start Adaptive Feed Ranking**, **MinHash+LSH Record Deduplication**, **Blocked Author Entity Resolution**, **NetworkX Citation PageRank**, **`mlxtend` FP-Growth + Item-CF Co-Save Recommendations**, **90%-Trimmed Z-Score Trend Spike Detection**, **13-Intent Dual-LLM RAG (`LM Studio qwen3.5-4b` + `Google Gemini gemini-3-flash-preview`)**, and a **10-Section Institutional Admin Dashboard** with an interactive **Collaboration vs. Social Network Graph** and **4-Level F9 Hierarchical Drill-Down** (`University -> Department -> Research Topic -> Individual Member`).

---

## 1. Complete Tooling Stack & Library Inventory

Verified directly from [pyproject.toml](file:///c:/Users/gagan/Desktop/team/BRO/pyproject.toml), [Dockerfile](file:///c:/Users/gagan/Desktop/team/BRO/Dockerfile), [docker-compose.yml](file:///c:/Users/gagan/Desktop/team/BRO/docker-compose.yml), and [frontend/package.json](file:///c:/Users/gagan/Desktop/team/BRO/frontend/package.json):

| Architectural Layer | Tool / Package | Version / Image | Exact Role & Connected Modules |
| :--- | :--- | :--- | :--- |
| **Container Runtime** | Docker Compose + Python Slim | `python:3.12-slim` | Orchestrates `pgvector`, `api`, `ui`, `db_explorer`, and `pipeline` CLI containers |
| **Database Engine** | PostgreSQL + `pgvector` | `pgvector/pgvector:pg16` | ACID OLTP store, HNSW `384`-d cosine vector index, English GIN FTS, `4` Star Schema views |
| **DB Driver & Migrations** | `psycopg[binary]`, `pgvector`, `sqlalchemy`, `alembic` | `>=3.2.0`, `>=0.3.6`, `>=2.0.0`, `>=1.13.0` | Connection pooling, JSONB/Vector codecs, deterministic schema revisions `0001`–`0005` |
| **Columnar Lakehouse** | `duckdb`, `pyarrow`, `pandas` | `>=1.1.0`, `>=17.0.0`, `>=2.2.0` | Reads `.parquet` snapshots in `data/commons/` for vectorized F9 OLAP aggregations |
| **PDF Parsing & OCR** | `pymupdf`, `tesseract-ocr`, `tesseract-ocr-eng` | `>=1.24.0`, apt system pkg | Dual-column academic layout extraction, dehyphenation, fallback 200-DPI English OCR |
| **Embeddings & Tensor** | `sentence-transformers`, `torch` | `>=3.0.0`, `>=2.3.0` (CPU wheel in Docker) | Generates L2-normalized `384`-d vectors using `BAAI/bge-small-en-v1.5` (cached in `hf_cache`) |
| **Data Mining & Graph** | `datasketch`, `mlxtend`, `networkx`, `scikit-learn` | `>=1.6.5`, `>=0.23.0`, `>=3.3`, `>=1.5.0` | MinHash+LSH deduplication, FP-Growth association rules, directed citation PageRank |
| **Backend API & Realtime** | `fastapi`, `uvicorn[standard]`, `websockets`, `python-multipart` | `>=0.115.0`, `>=0.30.0`, `>=13.0`, `>=0.0.9` | Serves `171` HTTP + `1` WebSocket route (`/ws/realtime`), multipart PDF/media uploads |
| **Config & HTTP Clients** | `pydantic`, `pydantic-settings`, `httpx` | `>=2.8.0`, `>=2.4.0`, `>=0.27.0` | Typed `.env` binding ([config.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/config.py)), async/sync HTTP clients for UI proxy, LLMs, OpenAlex/arXiv/S2 |
| **CLI & Formatting** | `typer`, `rich` | `>=0.12.0`, `>=13.7.0` | `research-pipeline` CLI (`14` subcommands) with tabular console summaries |
| **Frontend SPA** | `react`, `react-dom`, `vite`, `@vitejs/plugin-react` | `^18.3.1`, `^6.0.3`, `^4.3.4` | `30` React components (`20` user/shared views + `10` admin analytics views) using a `58px` minimal top bar + `230px` grouped user sidebar compiled to `frontend/dist` |
| **DB Schema Explorer** | Custom FastAPI App (`db_explorer.py`) + `streamlit` | `:8502` / `>=1.38.0` | Interactive PK/FK graph visualizer, table browser, secret-redacted read-only SQL console |
| **Automated Testing** | `pytest` | `>=8.0.0` (`pytest 9.2.0` live) | `39` end-to-end & unit tests across `12` test modules (`tests/*.py`) |

---

## 2. System Topology, Ports & Service Connections

### 2.1 End-to-End Architecture & Connection Topology Diagram

```mermaid
flowchart TB
    Browser["User / Admin Browser"]

    subgraph DevOrProdUI["Presentation & Reverse Proxy Tier"]
        ViteDev["Vite Dev Server (:5173)<br/>Proxies /api/* -> 127.0.0.1:8001 (ws: true)"]
        UIService["Docker UI Service: research_knowledge_ui (:8501)<br/>server.py serves frontend/dist (fallback ui/web)<br/>Proxies HTTP /api/* (360s) & WS /api/ws/*"]
        DBExplorer["Docker DB Explorer: research_knowledge_db_explorer (:8502)<br/>db_explorer.py (Read-Only SELECT/WITH + Secret Redaction)"]
    end

    subgraph BackendCore["Application & Analytics Tier (research_knowledge_api :8001)"]
        FastAPIApp["FastAPI Core (main.py: 27 routes)<br/>+ deps.py RBAC (resolve_user / resolve_admin_user)"]
        Routers["Modular Routers<br/>commons (47) · documents (14)<br/>mining_and_analytics (26, 20 admin) · social (57 + 1 WS)"]
        WSHub["RealtimeConnectionManager (realtime.py)<br/>/ws/realtime Push Events"]
        IngestPipe["ResearchIngestionPipeline (pipeline.py)<br/>PyMuPDF + OCR -> Chunker -> BGE-small"]
        QAPipe["ResearchQAPipeline (qa_pipeline.py)<br/>13-Intent Router -> Hybrid RAG -> Verify [S#]"]
        AdminOLAP["InstitutionalAnalyticsService (warehouse.py)<br/>+ admin_intelligence.py"]
    end

    subgraph Persistence["Storage & Lakehouse Tier"]
        PG["PostgreSQL 16 + pgvector (research_knowledge_db :5434->5432)<br/>62 Base Tables · 4 Star Schema Views · 153 Indexes<br/>HNSW Cosine + GIN FTS + Alembic 0005"]
        DuckDB["DuckDB In-Memory OLAP Engine<br/>Columnar Scans on 5 Core Parquet Files"]
        DiskData["Mounted Volume (./data:/app/data)<br/>raw/ (59) · library/ (1,147) · papers/ (24)<br/>commons/ (25: 11 Parquet + 11 JSONL) · uploads/ (1)"]
    end

    subgraph ExternalAndAI["External Services & AI Inference Connections"]
        LMStudio["LM Studio Server (host.docker.internal:1234/v1)<br/>qwen3.5-4b + optional /v1/embeddings + /api/v0/models"]
        Gemini["Google Gemini REST API<br/>generativelanguage.googleapis.com/v1beta<br/>gemini-3-flash-preview (+ 4 fallback models)"]
        ScholarAPIs["Scholarly & Feed Sources<br/>OpenAlex · arXiv Atom/PDF · Semantic Scholar · 11 RSS Feeds"]
    end

    Browser -->|"HTTP / WS"| UIService
    Browser -.->|"Local Dev Hot Reload"| ViteDev
    Browser -->|"Direct Schema Inspection"| DBExplorer

    ViteDev -->|"Dev API Proxy"| FastAPIApp
    UIService -->|"HTTP -> http://api:8001/*<br/>WS -> ws://api:8001/ws/*"| FastAPIApp
    DBExplorer -->|"Direct Read-Only psycopg -> pgvector:5432"| PG

    FastAPIApp --- Routers
    FastAPIApp --- WSHub
    FastAPIApp --- IngestPipe
    FastAPIApp --- QAPipe
    FastAPIApp --- AdminOLAP

    IngestPipe -->|"Upsert Papers, Pages & 384-d Passages"| PG
    IngestPipe -->|"Read/Write PDFs"| DiskData
    QAPipe -->|"ACL-Filtered HNSW + FTS SQL"| PG
    QAPipe -->|"Local Context <= ~5.2k tok"| LMStudio
    QAPipe -->|"Heavy Tasks / <=120k tok / Map-Reduce / Fallback"| Gemini
    AdminOLAP -->|"Live Counts, Alerts, Audit, Graphs"| PG
    AdminOLAP -->|"Direct Parquet Reads"| DuckDB
    DuckDB -.->|"Read .parquet"| DiskData
    Routers -->|"Concurrent Async Fan-Out (8s timeout)"| ScholarAPIs
    Routers -->|"Read/Write Avatars, Groups, DMs"| DiskData
```

### 2.2 Docker Services, Ports, Protocols & Entrypoints

| Service (`docker-compose.yml`) | Container Name | Port Mapping | Entrypoint | Upstream / Downstream Connections |
| :--- | :--- | :--- | :--- | :--- |
| **`pgvector`** | `research_knowledge_db` | Host `5434` $\rightarrow$ Container `5432` | `pgvector/pgvector:pg16` | Mounts `pgvector_data` & [db/init.sql](file:///c:/Users/gagan/Desktop/team/BRO/db/init.sql); polled by `pg_isready` every `5s` |
| **`api`** | `research_knowledge_api` | Host `8001` $\rightarrow$ Container `8001` | `uvicorn research_pipeline.api.main:app --host 0.0.0.0 --port 8001` | Connects to `pgvector:5432`, `http://host.docker.internal:1234/v1` (LM Studio), Gemini HTTPS, OpenAlex/arXiv/S2/RSS HTTPS; mounts `./data:/app/data` and `hf_cache` |
| **`ui`** | `research_knowledge_ui` | Host `8501` $\rightarrow$ Container `8501` | `uvicorn research_pipeline.ui.server:app --host 0.0.0.0 --port 8501` | Serves built `frontend/dist` (with fallback to legacy `ui/web`); proxies `/api/*` (`httpx` `360s` timeout) & `/api/ws/*` (`websockets`) to `http://api:8001` |
| **`db_explorer`** | `research_knowledge_db_explorer` | Host `8502` $\rightarrow$ Container `8502` | `uvicorn research_pipeline.ui.db_explorer:app --host 0.0.0.0 --port 8502` | Direct read-only connection to `pgvector:5432`; blocks non-`SELECT/WITH/SHOW/EXPLAIN` and redacts sensitive auth fields |
| **`pipeline`** | *CLI profile (`cli`)* | — | `research-pipeline` ([cli.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/cli.py)) | Connects to `pgvector:5432`, LM Studio, Gemini, External APIs, and `./data:/app/data` for offline batch ingestion, refresh, mining & evaluation |

### 2.3 External APIs & Curated RSS Feed Connections

All external scholarly connectors use `httpx` with explicit polite headers (`User-Agent: ResearchCommonsXYZ/0.4 (+https://xyzuniversity.edu.in)` in [external_search.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/mining/external_search.py)):

1. **OpenAlex Works API** ([openalex.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/sources/openalex.py)): `https://api.openalex.org/works` (abstract inverted-index reconstruction, citation edges, optional `OPENALEX_API_KEY` & `OPENALEX_EMAIL` polite pool).
2. **arXiv Atom & PDF Mirror** ([arxiv.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/sources/arxiv.py)): `https://export.arxiv.org/api/query` (Atom XML parsing) + open-access PDF download from `https://arxiv.org/pdf/{arxiv_id}.pdf`.
3. **Semantic Scholar Academic Graph** ([scholarly.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/collection/scholarly.py)): `https://api.semanticscholar.org/graph/v1/paper/search` (optional `SEMANTIC_SCHOLAR_API_KEY`; `8.0s` live search timeout, `900s` PostgreSQL `external_search_cache` TTL).
4. **11 Curated Academic & Lab RSS/Atom Feeds** ([rss_feeds.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/collection/rss_feeds.py)):
   - `MIT News — AI` (`https://news.mit.edu/rss/topic/artificial-intelligence2`) & `MIT News — Research` (`https://news.mit.edu/rss/research`)
   - `Berkeley BAIR Blog` (`https://bair.berkeley.edu/blog/feed.xml`), `Google Research Blog` (`https://research.google/blog/rss/`), `Hugging Face Blog` (`https://huggingface.co/blog/feed.xml`)
   - `Nature Research News` (`https://www.nature.com/nature.rss`)
   - Five daily arXiv feeds: `cs.AI`, `cs.LG`, `cs.DB`, `cs.CR`, `cs.RO` (`https://export.arxiv.org/rss/...`).

### 2.4 Configuration & Environment Integration ([config.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/config.py) & [.env.example](file:///c:/Users/gagan/Desktop/team/BRO/.env.example))

| Subsystem | Environment Variables | Default / Configured Values |
| :--- | :--- | :--- |
| **PostgreSQL** | `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Host `localhost:5434` / Docker `pgvector:5432`, DB `research_knowledge` |
| **Storage Paths** | `DATA_DIR`, `PAPERS_DIR`, `LIBRARY_INBOX_DIR`, `UPLOADS_DIR`, `MAX_UPLOAD_MB` | `data/`, `data/papers`, `data/library`, `data/uploads`, `50` MB (`1–250`) |
| **Chunking & OCR** | `CHUNK_SIZE_TOKENS`, `CHUNK_OVERLAP_TOKENS`, `MIN_CHUNK_TOKENS`, `OCR_ENABLED` | `380` tokens, `64` overlap, `45` min, OCR enabled (`200` DPI) |
| **Embeddings** | `EMBEDDING_PROVIDER`, `EMBEDDING_MODEL`, `EMBEDDING_DIMENSION`, `EMBEDDING_BATCH_SIZE`, `EMBEDDING_DEVICE` | `local`, `BAAI/bge-small-en-v1.5`, `384`, batch `32`, `cpu` in Docker / `auto` host |
| **Local LLM** | `LM_STUDIO_BASE_URL`, `LM_STUDIO_API_KEY`, `LM_STUDIO_MODEL`, `LM_STUDIO_MAX_TOKENS`, `LM_STUDIO_DISABLE_THINKING` | `http://host.docker.internal:1234/v1` (container) / `127.0.0.1:1234/v1`, `qwen3.5-4b`, `1800` max out |
| **Cloud LLM** | `LLM_PROVIDER`, `LLM_FALLBACK_TO_GEMINI`, `GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_BASE_URL`, `GEMINI_THINKING_BUDGET`, `FULL_DOC_BATCH_TOKENS` | `lm_studio` (`auto` in `.env.example`), fallback `true`, `gemini-3-flash-preview`, `120000` batch tokens |
| **External Search** | `OPENALEX_API_KEY`, `OPENALEX_EMAIL`, `SEMANTIC_SCHOLAR_API_KEY`, `EXTERNAL_SEARCH_TIMEOUT_SECONDS`, `EXTERNAL_SEARCH_CACHE_TTL_SECONDS` | `8.0s` fan-out timeout, `900s` DB cache TTL |
| **Auth & CORS** | `ALLOWED_EMAIL_DOMAIN`, `SESSION_TTL_DAYS`, `AUTH_REQUIRED`, `CORS_ORIGINS` | `xyzuniversity.edu.in`, `30` days, origins covering `:5173` & `:8501` |

---

## 3. Modular API Routes, WebSocket Protocol & CLI Interface

### 3.1 FastAPI Application Architecture (`171` HTTP + `1` WebSocket = `172` Live Routes)

`create_app()` in [main.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/api/main.py) instantiates `ResearchIngestionPipeline`, `ResearchQAPipeline`, `CommonsRepository`, `SocialRepository`, and `RealtimeConnectionManager`, binds asyncio loop hooks during FastAPI lifespan startup, attaches CORSMiddleware (`GET`, `POST`, `PUT`, `DELETE`, `PATCH`), and mounts four domain routers:

| Router Module | Route Count | Functional Domain & Guard |
| :--- | :--- | :--- |
| [main.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/api/main.py) | `27` HTTP | `/health`, `/`, `/auth/register`, `/auth/login`, `/auth/login/password`, `/auth/logout`, `/auth/me`, `/auth/profile`, `/auth/parse-email`, `/auth/status`, `/ask`, `/retrieve`, `/chats/*`, `/chat/conversations/*`, `/commons/stats` |
| [commons.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/api/routers/commons.py) | `47` HTTP | F1 interests/onboarding, F2 personalized feeds, votes, saves, views, hides, reports, comments, researchers, follow/topic toggles, leaderboard |
| [documents.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/api/routers/documents.py) | `14` HTTP | F3 PDF upload, full document/page/passage inspection, isolated user notes, custom collections, document sharing (`document_access`), PDF stream endpoint (`?token=`) |
| [mining_and_analytics.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/api/routers/mining_and_analytics.py) | `26` HTTP | F5 unified search & history, F6 recs & co-saves, F7 trends & alerts, F9 institutional dashboard, drilldown, departments, network, papers, pipeline health, evaluation, user moderation (**`20` admin-gated routes via `resolve_admin_user`**) |
| [social_and_messaging.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/api/routers/social_and_messaging.py) | `57` HTTP + `1` WS | Privacy profiles, friends & requests, 1-on-1 DMs & attachments, research groups/invitations/chat, item shares, notifications, WebSocket `/ws/realtime` |

**Complete List of the `20` Admin-Protected HTTP Endpoints (`resolve_admin_user` -> `HTTP 403` for non-admin):**
- `POST /dedup/run` — Rebuilds MinHash+LSH clusters, resolved author entities, and NetworkX Citation PageRank; writes `admin_audit_logs`.
- `POST /admin/monitoring/scan` — Triggers full anomaly & pipeline manifest scan; writes `admin_audit_logs`.
- `GET /admin/monitoring/alerts`, `POST /admin/monitoring/alerts/{alert_id}/review` — Lists & triages alerts (`investigated`, `dismissed`, `resolved`, `reviewed_confirmed` + moderation notes + `action_history`).
- `GET /analytics/dashboard`, `GET /analytics/drilldown`, `GET /analytics/departments`, `GET /analytics/trends`, `GET /analytics/network`, `GET /analytics/papers`, `GET /analytics/papers/{paper_id}` — Institutional KPIs, F9 4-level drill-down, DuckDB + PostgreSQL OLAP analytics, collaboration vs. social graph, bibliographic paper analytics.
- `GET /admin/pipeline-health`, `GET /admin/audit-logs`, `GET /admin/users/{user_id}/profile` — Redacted 11-subsystem health telemetry, immutable audit log, permitted user activity profile (no secrets/DMs).
- `GET /evaluation/reports`, `GET /evaluation/run`, `POST /evaluation/run` — Quantitative benchmark reports & live evaluation trigger.
- `POST /admin/users/{user_id}/role`, `POST /admin/users/{user_id}/block`, `POST /admin/users/{user_id}/revoke-sessions` — Role governance, account suspension/reactivation, forced session invalidation (all audit-logged).

### 3.2 Real-Time WebSocket Architecture ([realtime.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/api/realtime.py))

1. Browser connects to `ws://<host>:8501/api/ws/realtime?token=...` via [server.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/ui/server.py), which relays full-duplex WebSocket frames to `ws://api:8001/ws/realtime`.
2. `RealtimeConnectionManager` tracks active `WebSocket` sets keyed by `user_id` across open tabs and bridges synchronous FastAPI route handlers safely onto the running asyncio event loop using `dispatch_from_sync()` (`asyncio.run_coroutine_threadsafe`), pushing instant DM, group chat, share, friend request, and notification events while pruning disconnected sockets cleanly.

### 3.3 Typer CLI Entrypoints ([cli.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/cli.py))

All `14` CLI commands (`research-pipeline <cmd>`):
`init-db` · `ingest-arxiv` · `ingest-openalex` · `ingest-pdf` · `ingest-library` · `collect-commons` · `status` · `reindex` · `retrieve` · `ask` · `seed-platform` · `refresh-external` (`--schedule-minutes`) · `build-mining` · `evaluate` (`--output`).

---

## 4. Database Schema, Lakehouse Storage & Schema Explorer

### 4.1 Complete PostgreSQL 16 + `pgvector` Object Map (`62` Tables + `4` Star Schema Views)

Verified directly against `information_schema.tables` on `research_knowledge_db` at Alembic revision `0005_admin_audit_and_monitoring` (`153` indexes total):

| Schema Domain | Tables (`62` Base Tables + `4` Views) |
| :--- | :--- |
| **Core RAG, Documents & Access (`9`)** | `papers`, `passages`, `document_pages`, `document_access`, `library_collections`, `collection_items`, `chats`, `chat_messages`, `alembic_version` |
| **Auth, Identity & Governance (`5`)** | `user_profiles`, `user_sessions`, `user_blocks`, `admin_audit_logs`, `evaluation_runs` |
| **Campus Commons & Feed Personalization (`22`)** | `university_members`, `university_library_items`, `university_posts`, `university_comments`, `library_saves`, `member_follows`, `interests`, `user_interests`, `post_interests`, `user_followed_topics`, `user_interest_scores`, `recommendation_settings`, `feed_impressions`, `post_votes`, `saved_posts`, `post_views`, `hidden_posts`, `post_reports`, `user_activity`, `user_publications`, `user_saved_items`, `activity_events` |
| **Data Mining, Search & Monitoring (`13`)** | `external_catalog_records`, `external_search_cache`, `rss_articles`, `paper_citations`, `author_mentions`, `author_entities`, `dedup_clusters`, `dedup_record_links`, `paper_graph_metrics`, `paper_cosave_associations`, `trend_snapshots`, `monitoring_alerts`, `user_search_history` |
| **Social, Groups & Messaging (`13`)** | `friend_requests`, `friendships`, `conversations`, `conversation_participants`, `messages`, `message_attachments`, `groups`, `group_members`, `group_invitations`, `group_join_requests`, `group_messages`, `content_shares`, `notifications` |
| **Star Schema OLAP Views (`4` Views)** | `dim_department`, `dim_member`, `dim_paper`, `fact_research_activity` |

#### Alembic Schema Evolution (`0001` $\rightarrow$ `0005`)
1. `0001_commons_schema`: `vector` extension, institutional auth + `user_profiles`/`university_members` link, `papers` ACL (`visibility`, `owner_user_id`, `processing_status`, `ocr_pages`), `16` interests, behavioral scoring, `document_access`, `document_pages`.
2. `0002_dmw_complete_schema`: Normalized catalog, citations, dedup clusters, author entities, PageRank metrics, FP-Growth co-save matrix, monitoring alerts, `activity_events`, evaluation runs, and the `4` Star Schema views.
3. `0003_social_network_and_external_search`: Privacy preferences, friends, 1-on-1 DMs & attachments, research groups & chat, content shares, persistent notifications, `external_search_cache`, `user_search_history`.
4. `0004_admin_account_moderation`: Account moderation columns (`is_blocked`, `blocked_reason`) checked at session validation.
5. `0005_admin_audit_and_monitoring`: Immutable `admin_audit_logs` ledger and alert triage columns (`review_status`, `moderation_notes`, `action_history`).

### 4.2 Medallion Lakehouse, Apache Parquet Compression & DuckDB OLAP

```mermaid
flowchart LR
    Bronze["Bronze Layer (data/raw/)<br/>59 Raw API/RSS Snapshots"]
    Silver["Silver Operational Store (PostgreSQL 16)<br/>62 Tables + 4 Star Views + HNSW/GIN"]
    Gold["Gold Lakehouse (data/commons/)<br/>11 Parquet + 11 JSONL (5.73x Compression)"]
    Duck["DuckDB In-Memory OLAP<br/>Scans 5 Parquet Tables Zero-Copy"]
    Dash["F9 Institutional Admin Dashboard<br/>10 Analytics, Network, Audit & Health Pages"]

    Bronze -->|"Clean, Deduplicate, Embed (384-d)"| Silver
    Silver -->|"lakehouse.py Parquet/JSONL Export"| Gold
    Gold -->|"Columnar Pushdown Scans"| Duck
    Silver -->|"Live KPIs, Moderation & Drill-Down"| Dash
    Duck -->|"Fast Analytical Aggregations"| Dash
```

**Why PostgreSQL + DuckDB + Apache Parquet Together?**
- **PostgreSQL 16 + `pgvector`** powers transactional ACID OLTP (sessions, ACL-guarded uploads, votes, DMs, live `pgvector` HNSW similarity lookups).
- **DuckDB over Parquet** ([warehouse.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/analytics/warehouse.py)) executes fast vectorized analytical aggregations across exported `.parquet` snapshots (`5` core files) without acquiring row locks on busy OLTP tables.
- **Measured Compression Gain ([lakehouse.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/collection/lakehouse.py)):** Across all `11` exported lakehouse tables, **JSONL (`15,131,065` bytes) shrinks to Apache Parquet (`2,638,916` bytes)** — a **`5.73x` overall compression ratio** (reaching **`21.79x`** on `paper_citations` and **`14.02x`** on `member_follows`):

| Lakehouse Table (`data/commons/`) | JSONL Bytes | Parquet Bytes | Compression Ratio |
| :--- | ---: | ---: | ---: |
| `paper_citations` | `6,242,035` | `286,473` | **`21.79x`** |
| `activity_events` | `3,139,877` | `305,478` | **`10.28x`** |
| `papers_catalog` | `1,851,433` | `891,353` | **`2.08x`** |
| `library_saves` | `1,070,760` | `121,501` | **`8.81x`** |
| `external_catalog_with_duplicates` | `1,030,680` | `521,197` | **`1.98x`** |
| `rss_articles` | `601,820` | `287,483` | **`2.09x`** |
| `university_posts` | `585,569` | `144,070` | **`4.06x`** |
| `university_comments` | `468,289` | `52,840` | **`8.86x`** |
| `member_follows` | `78,213` | `5,580` | **`14.02x`** |
| `university_members` | `36,624` | `14,064` | **`2.60x`** |
| `author_mentions` | `25,765` | `8,877` | **`2.90x`** |
| **Total (`11` Exported Tables)** | **`15,131,065`** | **`2,638,916`** | **`5.73x`** |

**Disk Inventory (`./data`):** `data/library/` (`1,147` files across `BIO`, `CSE`, `CYB`, `DMW`, `ECE`, `ECO`, `PHY`, `ROB`), `data/papers/` (`24` files), `data/raw/` (`59` files across `arxiv`, `openalex`, `rss`, `semantic_scholar`), `data/commons/` (`25` files: `11` `.parquet` + `11` `.jsonl` + `collection_manifest.json`, `ground_truth.json`, `evaluation_results.json`), `data/uploads/` (`1` file across `attachments`, `avatars`, `group_images`).

**Read-Only Database Explorer (`:8502`, [db_explorer.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/ui/db_explorer.py)):** Introspects PostgreSQL system catalogs (`pg_class`, `pg_attribute`, PK/FK constraints, indexes, exact row counts), renders PK/FK dependency topology, enforces `validate_readonly_sql()` (allowing only single `SELECT`/`WITH`/`SHOW`/`EXPLAIN` statements and blocking DDL/DML keywords), formats `vector(384)` previews cleanly, and replaces sensitive credential columns with `[REDACTED]`.

---

## 5. Authentication, Access Control & Data Security

1. **Institutional Domain & Identity Extraction ([email_parser.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/auth/email_parser.py)):** Rejects non-`@xyzuniversity.edu.in` emails; extracts probable full name, department code (`cs`/`ai`/`ml` $\rightarrow$ `CSE`, `dmw`/`ds` $\rightarrow$ `DMW`, `cyb` $\rightarrow$ `CYB`, `rob`/`me` $\rightarrow$ `ROB`, `ece`/`iot` $\rightarrow$ `ECE`, `bio`/`bt` $\rightarrow$ `BIO`, `phy`/`math` $\rightarrow$ `PHY`, `eco`/`fin` $\rightarrow$ `ECO`), role, batch year, and university ID.
2. **Password & Token Cryptography ([local_auth.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/auth/local_auth.py)):** Per-user 16-byte random salt `scrypt(n=2^14, r=8, p=1, dklen=32)` verified in constant time (`hmac.compare_digest`); `secrets.token_urlsafe(36)` session tokens hashed with SHA-256 (`30`-day TTL).
3. **Request Guards & Auditability ([deps.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/api/deps.py)):** `resolve_user()` blocks suspended users (`is_blocked` $\rightarrow$ `HTTP 403` with `blocked_reason`); `resolve_admin_user()` enforces `role='admin'` across all `20` admin endpoints (`HTTP 403` for non-admin); admin actions append to `admin_audit_logs`.
4. **Private PDF SQL ACL Isolation ([postgres_store.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/storage/postgres_store.py)):** Every retrieval and unified search query checks `p.visibility = 'public' OR p.owner_user_id = %(auth_uid)s OR EXISTS (SELECT 1 FROM document_access ...)` inside SQL so private PDFs and personal notes are never exposed across accounts.

---

## 6. Intelligent Pipelines & Data Mining Algorithms (`F2`–`F9`)

### 6.1 Adaptive Personalized Research Feed (`F2` — [commons_store.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/storage/commons_store.py))
- **Behavioral Scoring & Clamping:** User interactions update `user_interest_scores` across `16` seed topics ([seed_interests.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/db/seed_interests.py)) using `save=+5.0`, `upvote/share=+4.0`, `comment/follow=+3.0`, `onboarding_interest/meaningful_read=+2.0`, `view=+1.0`, `hide=-5.0`, `report=-8.0` (clamped within `[-25.0, +80.0]`).
- **Automatic Cold-Start Weight Scheduler (`_automatic_alpha_profile`):** With $\text{maturity} = \min(1.0, \text{interaction\_count} / 25.0)$, normalized scoring automatically shifts from onboarding/popularity/freshness ($\alpha_{\text{explicit}} = 0.34 - 0.08m$, $\alpha_{\text{pop}} = \alpha_{\text{fresh}} = 0.22 - 0.10m$ with $\exp(-\text{age\_days}/28)$) toward behavior ($\alpha_{\text{behav}} = 0.04 + 0.24m$), plus follow signals (`0.14` vs `0.02`), topic boosts (`+0.10`), impression repeat penalties (`alpha_diversity_penalty=0.12`), and sliding-window reranking (`-0.08` repeated author, `-0.04` repeated dept, `-0.35` duplicate title).

### 6.2 PDF Layout Parser, Tesseract OCR & Dense Vector Indexing (`F3`)
- **[pymupdf_extractor.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/extraction/pymupdf_extractor.py):** Reconstructs dual-column reading order (`_order_blocks_reading_order`), detects numbered/Roman/standard section headers via median font size + bold signals, dehyphenates line wraps, and falls back to `page.get_textpage_ocr(language="eng", dpi=200, full=True)` on scanned/image pages (`< 20` chars).
- **[text_chunker.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/chunking/text_chunker.py) & [bge_embedder.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/embedding/bge_embedder.py):** Produces section-aware overlapping passages (`380` target tokens, `64` overlap, `45` min tokens) encoded into L2-normalized `384`-d vectors (`BAAI/bge-small-en-v1.5`, query prompt `"Represent this sentence for searching relevant passages: "`) stored in HNSW indexes.

### 6.3 Federated 4-Panel Search, MinHash+LSH, Author Resolution & PageRank (`F5`)
- **Unified Search ([unified_search.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/mining/unified_search.py)):** Fans out concurrently across **4 panels**: External Literature (OpenAlex + arXiv + Semantic Scholar live APIs + cached `external_catalog_records` + `rss_articles`), XYZ University Library (`0.36 kw + 0.46 sem + 0.12 pagerank + 0.06 pop` in hybrid mode), Campus Researchers, and Discussions (`0.40 kw + 0.45 sem + 0.15 pop`).
- **Record Deduplication ([dedup_and_entities.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/mining/dedup_and_entities.py)):** Exact identifiers (`DOI`, version-stripped `arXiv`, `OpenAlex ID`, normalized title) + **`128`-perm `MinHashLSH(threshold=0.55)`** over 4-char + 2-word title shingles, confirmed via Jaccard/SequenceMatcher (`_titles_compatible`) + `_authors_overlap` and clustered transitively via `_UnionFind` (`575` canonical clusters).
- **Author Entity Resolution:** Blocks on `(last, first_init)`, rejects differing middle initials or mismatched full first names (`SequenceMatcher < 0.82`), requires shared paper provenance when initial-only, resolving `36` clean entities with zero false collisions.
- **Citation PageRank ([citation_graph.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/mining/citation_graph.py)):** `NetworkX DiGraph` across `30,535` citations (`719` internal), personalized by `1.0 + log1p(cited_by_count)`, `nx.pagerank(..., alpha=0.85, max_iter=100, tol=1e-6)`, min-max normalized into `paper_graph_metrics` (`4,680` nodes).

### 6.4 Paper Co-Save Recommendations (`F6` — [recommendations.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/mining/recommendations.py))
- Mines frequent 2-itemsets via **`mlxtend` FP-Growth** (`min_support=0.025`, `max_len=2`, `min_threshold=0.05` confidence over papers saved by `>= 3` members) combined with **item-based CF** (`0.6 * cosine + 0.4 * jaccard`), storing top `10` co-save links per paper (`5,337` rules).

### 6.5 Trend Spike Intelligence & Explainable Monitoring (`F7` — [trends_and_monitoring.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/mining/trends_and_monitoring.py))
- Computes daily, weekly, and monthly sliding-window series using **90%-trimmed Z-scores** to distinguish localized breakout spikes from chronically popular topics.
- Scans for repeated/duplicate spam posts, abnormal voting/posting bursts, reported content, PDF processing failures, and ingestion errors (`13` active alerts), reviewed safely by humans (`open`, `investigated`, `reviewed_confirmed`, `resolved`, `dismissed`) with `moderation_notes` and `action_history`.

### 6.6 Dual-LLM 13-Intent RAG Assistant (`F8`)

```mermaid
sequenceDiagram
    actor User
    participant UI as React UI (:8501)
    participant API as FastAPI (:8001)
    participant Intent as Intent Router (13 Intents)
    participant PG as PostgreSQL + pgvector
    participant Router as AIProviderRouter
    participant Local as LM Studio (qwen3.5-4b)
    participant Cloud as Gemini (gemini-3-flash-preview)

    User->>UI: Send prompt (+ optional PDF selection)
    UI->>API: POST /chat/conversations/{id}/messages
    API->>PG: Validate session token, blocked state & document ACL
    API->>Intent: Normalize typos & classify intent (13 categories)

    alt Greeting / Unclear
        Intent-->>API: Return deterministic direct message
    else General Academic Question / Concept Explanation
        Intent-->>Router: GENERAL_SYSTEM_PROMPT (zero citations)
        Router->>Local: Low-latency completion (fallback Gemini)
    else Grounded Document Task (Summary, Page, Section, Term, Excerpt, Compare, Viva Qs)
        API->>PG: Page lookup OR ACL hybrid (HNSW cosine UNION English FTS)
        PG-->>API: Grounded sources [S1..Sk]
        alt Heavy Task OR Full Doc OR Tokens > Local Budget (~5.2k)
            Router->>Cloud: Single pass (<=120k) OR Map-Reduce segments
        else Compact Context
            Router->>Local: Execute grounded prompt (strip <think> tags)
        end
        API->>API: verify_and_clean_citations() removes unverified [S#]
    end
    API-->>UI: Persist turn & return AnswerResult + clickable source citations
```

Retrieval blends candidate unions using $\text{hybrid\_score} = 0.82\cdot\text{vec\_sim} + 0.12\cdot\text{text\_rank} + 0.10\cdot\text{title\_rank} + \text{summary\_boost} + \text{ref\_penalty} + \text{short\_penalty}$ (`-0.12` unrequested References, `-0.15` tiny `< 25` token chunks).

### 6.7 10-Section Institutional Admin Dashboard (`F9` — [frontend/src/components/admin/](file:///c:/Users/gagan/Desktop/team/BRO/frontend/src/components/admin/AdminDashboardShell.jsx))
Protected strictly by `role='admin'` (`OverviewAndDrilldown`, `DepartmentAnalyticsPage`, `ResearchTrendsPage`, `CollaborationNetworkPage`, `PaperAnalyticsPage`, `MemberAndModerationPage`, `MonitoringAlertsPage`, `DataPipelineHealthPage`, `EvaluationBenchmarksPage`, and `Admin Settings`):
- Live global filters (`7d`, `30d`, `90d`, `6m`, `12m`, `custom`, `all` + `department` + `topic`).
- Mandatory **F9 4-Level Hierarchical Drill-Down** (`University -> Department -> Research Topic -> Individual Member`) preserving context across views.
- Interactive **Collaboration Network** strictly distinguishing **`150` real research collaborations** (`4` cross-department) from **`10` social follow/group edges** across **`84` nodes**.
- **`11`-Subsystem Pipeline Health Monitor** (`Healthy`, `Running`, `Delayed`, `Failed`, `Not configured`) covering OpenAlex, arXiv, Semantic Scholar, RSS feeds, PDF text extraction, OCR, embedding indexing, failed PDF jobs, PostgreSQL connectivity, `pgvector`, and worker manifests without exposing secrets/paths.

---

## 7. Quantitative Benchmarks & Live Verification

Measured by [benchmark.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/evaluation/benchmark.py) ([evaluation_results.json](file:///c:/Users/gagan/Desktop/team/BRO/data/commons/evaluation_results.json), `2026-11-27T14:49:00.836162+00:00`):

| Evaluation Task | Metric | Baseline | Upgraded System |
| :--- | :--- | :--- | :--- |
| **Search** (`10` queries, `573` papers) | `P@5 / R@5 / MRR / NDCG@5` | Keyword: `0.6600 / 0.0903 / 0.9500 / 0.7145` | **Hybrid+PageRank:** **`0.8800 / 0.1958 / 1.0000 / 0.9047`** (`Sem`: `0.86 / 0.1252 / 1.0 / 0.8892`) |
| **Record Deduplication** (`30` pairs) | `Precision / Recall / F1` | Exact: `1.0000 / 0.5333 / 0.6957` (`16 TP, 14 FN`) | **Exact + MinHash/LSH:** **`1.0000 / 1.0000 / 1.0000`** (`30 TP, 0 FP, 0 FN`) |
| **Author Resolution** (`35` groups) | `Cluster Recall` / Non-Collision | — | **`0.9714`** (`34/35`) · Negative non-collision: **`True`** |
| **Researcher Matching** (`30` users) | `Precision@5 / Recall@5` | Popularity: `0.2200 / 0.1231` | **Affinity Matching:** **`0.5800 / 0.3298`** |
| **Paper Recs** (`88` regular members) | `P@5 / R@5 / NDCG@5` | Popularity: `0.0136 / 0.0105 / 0.0150` | **FP-Growth + Item-CF:** **`0.0932 / 0.0674 / 0.0985`** |
| **Trend Spike Detection** (`4` spikes) | `Precision / Recall / FPR` | — | **`1.0000 / 1.0000 / 0.0000`** |
| **Spam Detection** (`4` spam accounts) | `Precision / Recall / F1` | — | **`0.8000 / 1.0000 / 0.8889`** (`4 TP, 1 FP, 0 FN`) |
| **PDF Assistant (RAG)** | `Intent / Recall@5 / Citations` | — | **`1.0000` (`12/12`) / `1.0000` (`10/10`) / `True`** (`Answer Correctness` & `Grounding Quality`: **`Not evaluated`**) |

---

## 8. Verification Results, Limitations & Production Plan

### 8.1 Automated Verification & Operational Checks
- **Test Suite (`12` Modules, `39` Tests):** Verified across `test_auth.py`, `test_chunker.py`, `test_collection.py`, `test_commons_platform.py`, `test_db_explorer.py`, `test_dmw_mining_and_features.py`, `test_extractor.py`, `test_intent_and_lm_studio.py`, `test_pipeline_integration.py`, `test_rag_pipeline.py`, `test_social_external_and_messaging.py`, and `test_sources.py` (**`39 passed`** with `1` upstream `mlxtend` divide-by-zero `RuntimeWarning` in `association_rules.py`).
- **Frontend Production Bundle:** `Vite 6` (`npm run build`) compiles `63` modules across `30` component files (`20` user/shared UI views + `10` dedicated admin dashboard components under `frontend/src/components/admin/`).
- **Live Stack Connectivity:** Verified across ports `8501` (React SPA + HTTP/WS proxy), `8001` (FastAPI `171` HTTP + `1` WS routes), `8502` (DB Explorer PK/FK & read-only SQL console), and `5434` (`pgvector/pgvector:pg16` at revision `0005_admin_audit_and_monitoring`).

### 8.2 Methodological & Engineering Limitations
1. **Curated Synthetic Behavioral Ground Truth:** Long-horizon interaction logs blend real OpenAlex/arXiv/RSS scholarly records with synthetic campus behavior (`data/commons/ground_truth.json`); production campus scale will require recalibrating freshness half-lives and Z-score baselines.
2. **Unauthenticated External Rate Limits:** Unauthenticated Semantic Scholar calls encountered HTTP `429` throttling during bulk seed ingestion (`collection_manifest.json`), handled via timeout guards (`8.0s`), `900s` DB caching, and OpenAlex (`1,428` candidates) / arXiv (`1,125` candidates) / RSS (`508` articles) redundancy.
3. **Rule-Based Interest Bootstrapping:** Initial topic assignment relies on keyword patterns across `16` seeded domains before behavioral/embedding feedback enriches user vectors.
4. **Ungraded Generative Answers Offline:** Deterministic retrieval (`Recall@5 = 1.0`), intent accuracy (`1.0`), and citation tag verification (`True`) are measured cleanly, while `Answer Correctness` and `Grounding Quality` remain explicitly reported as **`Not evaluated`** without offline human grading.
5. **Single-Process WebSocket Hub:** `RealtimeConnectionManager` manages socket maps in-memory per FastAPI process; horizontal API scaling requires adding Redis Pub/Sub synchronization.

### 8.3 Campus Production Readiness Path
1. **SSO & Managed Quotas:** Connect `/auth/login` to XYZ University OIDC SSO and configure institutional keys (`OPENALEX_API_KEY`, `SEMANTIC_SCHOLAR_API_KEY`, `GEMINI_API_KEY`).
2. **Scheduled Pipeline Workers:** Schedule `research-pipeline refresh-external --schedule-minutes 180` and `research-pipeline build-mining` so Parquet lakehouse snapshots stay synced for DuckDB.
3. **Horizontal Realtime & Shared GPU LLM Serving:** Back `RealtimeConnectionManager` with Redis Pub/Sub and point `LM_STUDIO_BASE_URL` to a pooled vLLM/OpenAI-compatible GPU inference endpoint.
