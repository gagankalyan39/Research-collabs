# Research Commons for XYZ University

**An institutional academic research discovery, unified federated search, social collaboration, real-time messaging, trend & anomaly monitoring, dual-LLM RAG assistant, Apache Parquet/DuckDB lakehouse, and governance analytics platform built for XYZ University (Data Mining and Warehousing Course Project).**

---

## Project Overview

**Research Commons for XYZ University** unifies students, faculty, researchers, and university administrators inside one local-first academic intelligence platform spanning all **F1–F9** Data Mining and Warehousing (DMW) subsystems plus live scholarly search, real-time campus collaboration, and an isolated PostgreSQL Schema Explorer:

- **F1 — Institutional Identity, Profiles & Access Control:** Enforces `@xyzuniversity.edu.in` domain registration/login (`ALLOWED_EMAIL_DOMAIN`), automated email metadata parsing (`email_parser.py` inferring name, roll/university ID, department, role, and cohort year), per-user salted `scrypt` password hashing, SHA-256 session tokens (`30`-day TTL), onboarding across `16` research interests, custom publication links, researcher follows, topic follows, strict `role='admin'` guards (`HTTP 403`), and account suspension checks (`is_blocked`).
- **F2 — Adaptive Personalized Research Feed:** Multi-tab feed (`For You`, `Following`, `Latest`, `Trending`, `Saved Posts`, `Related Research`, `Not Interested`) powered by automatic interaction-maturity weight scheduling (`_automatic_alpha_profile`), clamped topic affinity learning (`[-25.0, +80.0]`), `24h` impression dampening, author/department/title diversity reranking, and transparent `"Why Recommended"` tags.
- **F3 — Research Library, OCR & Private Workspaces:** Institutional library across `8` departments (`CSE`, `DMW`, `CYB`, `ROB`, `ECE`, `BIO`, `PHY`, `ECO`) paired with private/shared PDF uploads (`<= 50 MB`), SQL-enforced per-user ACLs (`visibility`, `owner_user_id`, `document_access`), layout-aware two-column **PyMuPDF + Tesseract OCR (`200 DPI`)** extraction, personal collections, isolated private notes, curated RSS articles, and page-by-page inspection.
- **F4 — Ethical Data Collection & Medallion Lakehouse (`data/`):** Polite REST collectors across **OpenAlex**, **arXiv**, **Semantic Scholar**, and **11 curated RSS/Atom feeds** archiving verbatim Bronze payloads (`data/raw/`), normalized Silver PostgreSQL tables (`62` tables, `4` Star Schema views, `153` indexes), and Gold **JSONL + Apache Parquet** lakehouse tables (`data/commons/`, `11` tables achieving **`5.73x`** overall Parquet compression) with an incremental `--schedule-minutes` scheduler.
- **F5 — Unified 4-Panel Search, Deduplication, Entities & PageRank:** Single-query search fanning out across **External Papers & Articles** (concurrent live OpenAlex/arXiv/S2 + DB cache + RSS), **XYZ University Library**, **Researchers**, and **Posts & Discussions** using English GIN Full-Text Search, `384`-d `pgvector` HNSW cosine similarity, NetworkX Citation PageRank (`alpha=0.85`), two-stage exact + **`MinHashLSH(threshold=0.55, num_perm=128)`** duplicate clustering, and blocked Author Entity Resolution.
- **F6 — Multi-Tier Co-Save & Paper Recommendation Engine:** Combines **`mlxtend` FP-Growth** frequent 2-itemset rules (`min_support=0.025`, `confidence >= 0.05`) with item-based Collaborative Filtering (`0.6 * cosine + 0.4 * jaccard`), surfacing personalized suggestions and *"Members who saved this also saved"* associations alongside cold-start fallbacks.
- **F7 — Sliding-Window Trend Intelligence & Explainable Monitoring:** Tracks Daily/Weekly/Monthly and Department topic velocities using **90%-trimmed Z-score** spike detection to isolate emerging topic surges from evergreen baselines, paired with explainable spam/burst/report/PDF-failure detectors and human triage dispositions (`open`, `investigated`, `reviewed_confirmed`, `resolved`, `dismissed`) with `moderation_notes` and `action_history`.
- **F8 — Context-Aware 13-Intent Dual-LLM AI Assistant:** Deterministic typo-normalized intent router handling greetings and general academic Q&A cleanly alongside access-scoped hybrid RAG, page-exact queries (`document_pages`), pasted-excerpt breakdowns, study question generation, document comparison, full-document Map-Reduce synthesis, dynamic local **LM Studio (`qwen3.5-4b`)** $\leftrightarrow$ **Google Gemini (`gemini-3-flash-preview` + fallback chain)** routing, and strict `[S#]` citation verification (`verify_and_clean_citations`).
- **F9 — 10-Section Institutional Admin Dashboard & F9 Drill-Down:** Dedicated administrator console (`HTTP 403` for non-admin) featuring global date/department/topic filters, PostgreSQL Star Schema + in-memory **DuckDB Parquet OLAP**, an interactive **Collaboration Network** separating actual co-author/shared-project edges from social ties, mandatory **`University -> Department -> Topic -> Individual Member`** drill-down, member role/suspension controls, immutable `admin_audit_logs`, `11`-subsystem Pipeline Health monitoring, Evaluation Benchmarks, and Admin Settings.
- **Social Collaboration, Real-Time Messaging & DB Explorer (`:8502`):** Bidirectional Friend Zone, 1-on-1 Direct Messages & attachments, public/private Research Groups & group chat, in-app sharing, live notifications pushed over `/ws/realtime` WebSockets, clean categorized post-login workspace UI (`58px` top header + `230px` grouped sidebar), and standalone read-only PostgreSQL PK/FK Visualizer (`db_explorer.py`, `:8502`).

---

## System Architecture & Connections

```mermaid
flowchart TB
    Browser["Browser Client (Researchers, Faculty, Super Admin)"]

    subgraph FrontendAndProxy["Presentation & Proxy Tier"]
        Vite["Vite Dev Server (:5173)<br/>Proxies /api/* -> 127.0.0.1:8001 (ws: true)"]
        UIServer["UI Proxy Service: research_knowledge_ui (:8501)<br/>Serves React 18 + Vite 6 Bundle (frontend/dist)<br/>Proxies HTTP /api/* & WS /api/ws/*"]
        DBExp["DB Explorer: research_knowledge_db_explorer (:8502)<br/>Read-Only SQL Console, Secret Redaction & PK/FK ERD"]
    end

    subgraph BackendAPI["Application & Analytics Tier (research_knowledge_api :8001)"]
        FastAPI["FastAPI App (171 HTTP + 1 WebSocket Route)<br/>main.py + commons + documents + mining_and_analytics + social_and_messaging"]
        AuthACL["Auth & RBAC (deps.py · scrypt · SHA-256 Sessions · SQL ACLs)"]
        Mining["F5–F7 Mining Engines<br/>Unified Search · MinHash+LSH · Author Entities · PageRank · FP-Growth · Z-Score Spikes"]
        RAG["F8 Dual-LLM RAG<br/>13-Intent Router · Hybrid HNSW+FTS · LM Studio (qwen3.5-4b) / Gemini · [S#] Verifier"]
        AdminOLAP["F9 Institutional Intelligence<br/>Star Schema Queries + DuckDB Parquet OLAP + Audit Logs"]
    end

    subgraph StorageAndLakehouse["Storage & Lakehouse Tier"]
        PG["PostgreSQL 16 + pgvector (:5434 -> 5432)<br/>62 Base Tables · 4 Star Schema Views · 153 Indexes · Alembic 0005"]
        Duck["DuckDB In-Memory OLAP<br/>Vectorized Scans Over Gold Parquet"]
        Lakehouse["Data Lakehouse & Corpus (./data:/app/data)<br/>raw/ (Bronze) · library/ & papers/ (PDFs) · commons/ (11 Parquet + 11 JSONL, 5.73x)"]
    end

    subgraph ExternalConnections["External AI & Scholarly Connections"]
        LMS["LM Studio (host.docker.internal:1234/v1)"]
        Gem["Google Gemini REST API (generativelanguage.googleapis.com/v1beta)"]
        Scholar["OpenAlex · arXiv Atom/PDF · Semantic Scholar · 11 Curated RSS Feeds"]
    end

    Browser --> UIServer
    Browser -.-> Vite
    Browser --> DBExp
    Vite --> FastAPI
    UIServer -->|"/api/* & /api/ws/*"| FastAPI
    DBExp -->|"SELECT/WITH Only"| PG
    FastAPI --- AuthACL
    FastAPI --- Mining
    FastAPI --- RAG
    FastAPI --- AdminOLAP
    AuthACL --> PG
    Mining --> PG
    RAG --> PG
    AdminOLAP --> PG
    AdminOLAP --> Duck
    Duck -.->|"Zero-Copy Columnar Read"| Lakehouse
    RAG --> LMS
    RAG --> Gem
    Mining --> Scholar
```

---

## Technology Stack

| Layer | Technology & Packages | Purpose |
| :--- | :--- | :--- |
| **Frontend SPA** | `React 18.3.1`, `Vite 6.0.3`, Responsive Dark CSS | Post-login clean sidebar + top search workspace, `20` user/shared components, `10` dedicated Admin Dashboard modules |
| **Backend API & WS** | `Python 3.12`, `FastAPI >=0.115`, `Uvicorn >=0.30`, `websockets >=13`, `Pydantic >=2.8`, `Typer >=0.12` | `171` HTTP routes + `/ws/realtime` push hub across `5` API modules, `14` CLI commands |
| **Relational & Vector DB** | `PostgreSQL 16` (`pgvector/pgvector:pg16`), `pgvector >=0.3.6`, `psycopg >=3.2`, `SQLAlchemy >=2.0`, `Alembic >=1.13` | `62` tables, `4` Star Schema views, `153` indexes (HNSW `384`-d cosine + GIN English FTS), revisions `0001`–`0005` |
| **Lakehouse & OLAP** | `DuckDB >=1.1`, `PyArrow >=17`, `Pandas >=2.2` | In-memory columnar SQL over `.parquet` snapshots (`5.73x` total compression vs. JSONL) |
| **PDF Parsing & Embeddings** | `PyMuPDF >=1.24`, `tesseract-ocr` (`eng`), `sentence-transformers >=3.0`, CPU `PyTorch >=2.3` | Two-column reading order, heading detection, `200 DPI` OCR fallback, `BAAI/bge-small-en-v1.5` (`384`-d) |
| **Mining & Graph ML** | `datasketch >=1.6.5`, `networkx >=3.3`, `mlxtend >=0.23`, `scikit-learn >=1.5` | `MinHash`/`MinHashLSH`, directed citation PageRank, FP-Growth association rules, TF/IDF/CF scoring |
| **AI Inference** | `LM Studio` (`qwen3.5-4b`) + `Google Gemini` (`gemini-3-flash-preview` + fallback chain) | Adaptive local/cloud routing (`AIProviderRouter`), `<think>` stripping, Map-Reduce summarization |
| **DB Explorer & Tooling** | `db_explorer.py` (`:8502`), `pytest >=8.0` (`pytest 9.2.0` live) | Interactive PK/FK ERD + secret-redacted read-only SQL console; `39` tests across `12` test modules |

---

## Repository Structure

```text
├── alembic/                              # Deterministic SQLAlchemy + Alembic migrations
│   ├── env.py
│   └── versions/
│       ├── 0001_commons_schema.py        # vector ext, auth/onboarding, 16 interests, feed scoring, doc ACL & pages
│       ├── 0002_dmw_complete_schema.py   # External catalog, RSS, citations, dedup, entities, PageRank, alerts, 4 Star views
│       ├── 0003_social_network_and_external_search.py  # Extended profiles, friends, DMs, groups, shares, notifications, cache
│       ├── 0004_admin_account_moderation.py            # Account blocking (is_blocked, blocked_reason, moderation audit fields)
│       └── 0005_admin_audit_and_monitoring.py          # admin_audit_logs & alert triage review_status/action_history
├── data/
│   ├── raw/                              # Bronze raw API JSON / Atom XML dumps (OpenAlex, arXiv, S2, RSS)
│   ├── library/                          # Institutional PDF library across 8 department directories (CSE..ECO) + .meta.json
│   ├── papers/                           # Direct downloaded & uploaded PDF manuscripts
│   ├── uploads/                          # Runtime user avatars, group images & message attachments (gitignored)
│   └── commons/                          # Gold 11 Parquet + 11 JSONL datasets, manifest, ground_truth.json & evaluation_results.json
├── db/init.sql                           # Base PostgreSQL + pgvector DDL
├── frontend/
│   ├── index.html & package.json         # React 18 + Vite 6 SPA shell (`Research Commons for XYZ University`)
│   ├── public/favicon.png                # XYZ University crest favicon (64x64)
│   └── src/
│       ├── App.jsx & styles.css          # Auth gate, 58px top bar, 230px grouped workspace sidebar, dark theme
│       ├── api.js & utils/               # Bearer/WS helpers, XSS-safe Markdown renderer, shared chat helpers
│       ├── assets/                       # xyz-university-logo.png, xyz-university-crest.png, robot-assistant.jpg
│       └── components/
│           ├── LandingAuth.jsx, HomeView.jsx, OnboardingModal.jsx, SettingsView.jsx
│           ├── FeedView.jsx, PostDetailModal.jsx, UnifiedSearchView.jsx, LibraryView.jsx
│           ├── ResearchersView.jsx, FriendsZoneView.jsx, MessagesView.jsx, GroupsView.jsx
│           ├── ShareModal.jsx, NotificationsBell.jsx, UserProfileView.jsx, TrendsMonitoringView.jsx
│           ├── AssistantView.jsx, FloatingChatbot.jsx, AdminAnalyticsView.jsx, ErrorBoundary.jsx
│           └── admin/                    # 10-page Institutional Admin Portal (AdminDashboardShell, OverviewAndDrilldown, DepartmentAnalyticsPage, ResearchTrendsPage, CollaborationNetworkPage, PaperAnalyticsPage, MemberAndModerationPage, MonitoringAndPipelinePages, EvaluationBenchmarksPage, AdminCharts)
├── src/research_pipeline/
│   ├── config.py, models.py, pipeline.py, cli.py
│   ├── analytics/                        # warehouse.py (DuckDB Parquet OLAP + F9 drill-down) & admin_intelligence.py
│   ├── api/                              # main.py, deps.py (RBAC/block checks), realtime.py (/ws/realtime), schemas.py, routers/ (commons, documents, mining_and_analytics, social_and_messaging)
│   ├── auth/                             # email_parser.py (@xyzuniversity.edu.in parser) & local_auth.py (scrypt + SHA-256)
│   ├── chunking/, extraction/, embedding/# Section-aware chunker (380/64/45), PyMuPDF + OCR, BGE-small (384-d)
│   ├── collection/                       # departments.py, scholarly.py, rss_feeds.py, synthetic_commons.py, lakehouse.py, runner.py
│   ├── db/                               # models.py (ORM) & seed_interests.py (16 topics + behavioral weights)
│   ├── evaluation/benchmark.py           # Quantitative baseline vs. upgraded model evaluator
│   ├── mining/                           # unified_search.py, external_search.py, dedup_and_entities.py, citation_graph.py, recommendations.py, trends_and_monitoring.py
│   ├── rag/                              # intent.py (13 intents), context.py, lm_studio.py (AIProviderRouter), gemini_client.py, qa_pipeline.py
│   ├── sources/                          # arxiv.py, openalex.py, local_library.py, base.py
│   ├── storage/                          # postgres_store.py, commons_store.py, social_store.py
│   └── ui/                               # server.py (:8501 SPA + /api/* & /api/ws/* proxy), db_explorer.py (:8502), web/ fallback
├── tests/                                # 12 automated test modules (39 tests total)
├── ARCHITECTURE.md                       # Complete technical system blueprint & ER diagram
├── TECHNICAL_REPORT.md                   # Complete DMW tooling, connections, schema & evaluation report
├── Dockerfile & docker-compose.yml       # 5-service Docker orchestration
└── pyproject.toml                        # Dependencies & `research-pipeline` CLI entrypoint
```

---

## Core Architecture Deep Dive

### 1. Security, Institutional Auth & Account Governance (`F1`)
- **Email Parsing & Validation ([email_parser.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/auth/email_parser.py)):** Restricts registration and password login to `@xyzuniversity.edu.in` (`ALLOWED_EMAIL_DOMAIN`). Parses institutional usernames (e.g., `hello.eai24@xyzuniversity.edu.in`, `dr.kavya.menon@xyzuniversity.edu.in`) into probable display name, university ID, department (`CSE`, `DMW`, `CYB`, `ROB`, `ECE`, `BIO`, `PHY`, `ECO`), role, and cohort year.
- **Cryptography ([local_auth.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/auth/local_auth.py)):** Passwords use per-user 16-byte salted **`scrypt(n=2^14, r=8, p=1, dklen=32)`** compared with `hmac.compare_digest`. Sessions issue `secrets.token_urlsafe(36)` tokens hashed with SHA-256 (`30`-day TTL).
- **Zero Frontend Trust ([deps.py](file:///c:/Users/gagan/Desktop/team/BRO/src/research_pipeline/api/deps.py)):** `resolve_user()` validates every session against PostgreSQL and immediately rejects blocked accounts (`is_blocked=TRUE` $\rightarrow$ `HTTP 403`). `resolve_admin_user()` enforces `role == 'admin'` on all `20` admin endpoints (`HTTP 403` for ordinary users). Private documents are isolated at the SQL predicate level via `visibility`, `owner_user_id`, and `document_access`.

### 2. PostgreSQL + `pgvector` + DuckDB Lakehouse (`F4`)
- **Operational Store (`62` tables, `4` views, `153` indexes):** PostgreSQL handles concurrent OLTP writes, WebSocket-backed DMs/groups, HNSW cosine nearest-neighbor lookups (`passages.embedding`), and GIN English FTS (`papers.title`, `passages.text`).
- **Gold Parquet Lakehouse + DuckDB OLAP:** Exported snapshots (`data/commons/*.parquet`) shrink **`15,131,065` bytes JSONL** down to **`2,638,916` bytes Parquet (`5.73x` compression)** — reaching **`21.79x`** on `paper_citations`. `InstitutionalAnalyticsService` runs vectorized DuckDB queries over Parquet alongside PostgreSQL Star Schema views (`dim_department`, `dim_member`, `dim_paper`, `fact_research_activity`), eliminating OLAP lock contention against live users.

### 3. Intelligent Data Mining & Dual-LLM Engines (`F2`, `F3`, `F5`–`F9`)
- **Cold-Start Adaptive Feed (`F2`):** Logs weighted interactions (`save=+5`, `upvote/share=+4`, `comment/follow=+3`, `onboarding/meaningful_read=+2`, `view=+1`, `hide=-5`, `report=-8`; clamped `[-25, +80]`). `_automatic_alpha_profile` shifts weights automatically along $\text{maturity} = \min(1.0, \text{interactions}/25)$ from explicit interests & recency toward learned behavior, followed by sliding-window author (`-0.08`), department (`-0.04`), and duplicate-title (`-0.35`) reranking.
- **PDF Extraction & Indexing (`F3`):** Two-column layout ordering, font/outline heading recovery, dehyphenation, automatic Tesseract OCR (`200 DPI`) on scanned/image pages, overlapping section-aware chunking (`380` target tokens, `64` overlap, `45` min), and normalized `384`-d `BAAI/bge-small-en-v1.5` HNSW indexing.
- **4-Panel Search, MinHash+LSH, Entities & PageRank (`F5`):** Concurrent external OpenAlex/arXiv/S2 + local cache + Library (`0.36 kw + 0.46 sem + 0.12 pagerank + 0.06 pop`) + Researchers + Discussions. Combines exact identifier matching (`DOI`, `arXiv`, `OpenAlex`) with **`128`-perm `MinHashLSH(threshold=0.55)`**, blocked Author Entity Resolution (`SequenceMatcher >= 0.82` & middle-initial veto), and NetworkX Citation PageRank (`alpha=0.85`).
- **Co-Save Recommender (`F6`):** `mlxtend` FP-Growth (`min_support=0.025`, `max_len=2`) + item CF (`0.6*cosine + 0.4*jaccard`) stored in `paper_cosave_associations`.
- **Trend Spikes & Monitoring (`F7`):** Sliding-window **90%-trimmed Z-score** detector separating breakout surges from evergreen topics, paired with explainable spam/burst/PDF-failure detectors and human alert triage (`admin_audit_logs` + `action_history`).
- **13-Intent Dual-LLM Assistant (`F8`):** Routes greetings and general AI/ML questions cleanly alongside page/section/term/excerpt/viva/comparison RAG (`0.82*vec + 0.12*fts + 0.10*title`), selecting local LM Studio (`qwen3.5-4b`) for concise queries and Gemini (`gemini-3-flash-preview` + Map-Reduce fallback) for heavy/long documents, then cleaning unverified `[S#]` markers via `verify_and_clean_citations()`.
- **10-Section Institutional Admin Dashboard (`F9`):** Protected strictly behind `role='admin'`, covering Institutional Overview + 4-level hierarchical drill-down (`University -> Department -> Topic -> Member`), Department Analytics, Research Trends, interactive Collaboration vs. Social Network, Research Paper Analytics, Member Management & Audit Log, Monitoring & Alerts, 11-Subsystem Pipeline Health, Evaluation Benchmarks (reporting `"Not evaluated"` honestly for ungraded LLM prose), and Admin Settings.

---

## Environment Configuration

Copy `.env.example` to `.env` (**never commit `.env` to Git**) and adjust values as needed:

```dotenv
# Database (PostgreSQL + pgvector)
POSTGRES_HOST=localhost
POSTGRES_PORT=5434
POSTGRES_DB=research_knowledge
POSTGRES_USER=postgres
POSTGRES_PASSWORD=postgres

# Local file storage & chunking
DATA_DIR=data
CHUNK_SIZE_TOKENS=380
CHUNK_OVERLAP_TOKENS=64
MIN_CHUNK_TOKENS=45

# Embeddings & AI Models (keep secrets in .env only)
EMBEDDING_MODEL=BAAI/bge-small-en-v1.5
LLM_PROVIDER=auto
LM_STUDIO_BASE_URL=http://host.docker.internal:1234/v1
LM_STUDIO_MODEL=qwen3.5-4b
GEMINI_API_KEY=your_gemini_api_key_if_enabled
GEMINI_MODEL=gemini-3-flash-preview
FULL_DOC_BATCH_TOKENS=120000

# Institutional Auth
ALLOWED_EMAIL_DOMAIN=xyzuniversity.edu.in
SESSION_TTL_DAYS=30
AUTH_REQUIRED=false
```

---

## Quick Start with Docker Compose (Recommended)

1. **Build the React frontend bundle:**
   ```bash
   cd frontend
   npm install
   npm run build
   cd ..
   ```
2. **Start PostgreSQL + API + UI + DB Explorer containers:**
   ```bash
   docker compose up -d --build
   docker compose build pipeline
   ```
3. **Apply all Alembic migrations (`0001`–`0005`):**
   ```bash
   docker compose exec -T api alembic upgrade head
   ```
4. **Build embeddings, dedup clusters, entities, PageRank, co-saves & alerts:**
   ```bash
   docker compose exec -T api research-pipeline build-mining
   ```
5. **Access all live interfaces:**
   - **Research Commons Web UI:** [http://127.0.0.1:8501](http://127.0.0.1:8501)
   - **Database PK/FK Explorer (Read-Only):** [http://127.0.0.1:8502](http://127.0.0.1:8502)
   - **FastAPI Interactive OpenAPI Docs:** [http://127.0.0.1:8001/docs](http://127.0.0.1:8001/docs)
   - **PostgreSQL + pgvector:** `localhost:5434` (`pgvector` service inside Docker at `pgvector:5432`)

---

## Local Startup (Without Docker for App Services)

1. Start PostgreSQL 16 + `pgvector` (or run `docker compose up -d pgvector`).
2. Install Python dependencies (`>=3.11`):
   ```bash
   pip install -e .
   ```
3. Run migrations, initialize storage, and build mining indexes:
   ```bash
   alembic upgrade head
   research-pipeline init-db
   research-pipeline seed-platform
   research-pipeline build-mining
   ```
4. Build and serve frontend, backend API, and optional DB Explorer:
   ```bash
   cd frontend && npm install && npm run build && cd ..
   uvicorn research_pipeline.api.main:app --host 0.0.0.0 --port 8001
   uvicorn research_pipeline.ui.server:app --host 0.0.0.0 --port 8501
   uvicorn research_pipeline.ui.db_explorer:app --host 0.0.0.0 --port 8502
   ```

---

## CLI Commands, Evaluation & Automated Tests

```bash
# 1. Corpus collection, seeding & incremental scheduler
docker compose exec -T api research-pipeline collect-commons --target-papers 560 --seed 42
docker compose exec -T api research-pipeline refresh-external --max-new-papers 2
docker compose exec -T api research-pipeline refresh-external --schedule-minutes 360 --max-new-papers 2
docker compose exec -T api research-pipeline seed-platform
docker compose exec -T api research-pipeline build-mining

# 2. Direct ingestion & RAG CLI
docker compose exec -T api research-pipeline ingest-arxiv --query "retrieval augmented generation" --max-results 3
docker compose exec -T api research-pipeline ingest-openalex --query "HNSW vector search" --max-results 3
docker compose exec -T api research-pipeline ingest-pdf path/to/paper.pdf
docker compose exec -T api research-pipeline ingest-library
docker compose exec -T api research-pipeline retrieve "hybrid vector search" --top-k 5
docker compose exec -T api research-pipeline ask "Summarize key findings" --paper-id 1
docker compose exec -T api research-pipeline status

# 3. Quantitative benchmark evaluation (saved to data/commons/evaluation_results.json)
docker compose exec -T api research-pipeline evaluate --output data/commons/evaluation_results.json

# 4. Full automated test suite (39 tests across 12 modules)
docker exec research_knowledge_api pytest -v
```

### Verified Quantitative Benchmark Summary (`data/commons/evaluation_results.json`)

| Task | Baseline | Upgraded System |
| :--- | :--- | :--- |
| **Search (`10` queries, `573` papers)** | Keyword FTS: `P@5=0.6600, R@5=0.0903, MRR=0.9500, NDCG@5=0.7145` | **Hybrid + Citation PageRank:** `P@5=0.8800, R@5=0.1958, MRR=1.0000, NDCG@5=0.9047` |
| **Record Deduplication (`30` pairs)** | Exact ID/Title: `P=1.0000, R=0.5333, F1=0.6957` | **MinHash+LSH (`128` perm, `0.55`):** `P=1.0000, R=1.0000, F1=1.0000` |
| **Author Entity Resolution (`35` groups)** | — | **Blocked Parser + Provenance Guard:** `Cluster Recall=0.9714` (`34/35`), non-collision `True` |
| **Researcher Matching (`30` members)** | Popularity: `P@5=0.2200, R@5=0.1231` | **Affinity Matching:** `P@5=0.5800, R@5=0.3298` |
| **Paper Recs (`88` users)** | Popularity: `P@5=0.0136, R@5=0.0105, NDCG@5=0.0150` | **FP-Growth + Item-CF Co-Save:** `P@5=0.0932, R@5=0.0674, NDCG@5=0.0985` |
| **Trend Spikes / Spam / PDF RAG** | — | Spikes `P/R/FPR = 1.0/1.0/0.0`; Spam `P/R/F1 = 0.80/1.0/0.8889`; RAG Intent `1.0 (12/12)`, `Retrieval R@5 = 1.0 (10/10)` (`Answer Correctness`/`Grounding Quality`: `Not evaluated`) |

---

## Complete API Surface (`171` HTTP + `1` WebSocket = `172` Live Routes)

Inspect live interactive schemas at `GET /docs`:

- **Core, Auth & Conversational RAG (`main.py` — `27` routes):** `/`, `/health`, `/commons/stats`, `/auth/status`, `/auth/parse-email`, `/auth/register`, `/auth/login`, `/auth/login/password`, `/auth/logout`, `/auth/me`, `/auth/profile`, `/retrieve`, `/ask`, `/chats/*`, `/chat/conversations/*`
- **Commons Feed, Interests & Library (`commons.py` — `47` routes):** `/interests`, `/users/me/interests`, `/users/me/topics*`, `/recommendations/settings`, `/activity/events`, `/feed*`, `/posts*`, `/researchers*`, `/library/collections*`, `/library/saved*`, `/library/shared`, `/library/rss`
- **Documents & Ingestion (`documents.py` — `14` routes):** `/documents/upload`, `/documents/upload-pdf`, `/documents*`, `/papers*`, `/reindex`, `/ingest/arxiv`, `/ingest/openalex`
- **Search, Mining, Monitoring & Admin Governance (`mining_and_analytics.py` — `26` routes, `20` admin-gated):** `/search/unified`, `/search/history`, `/dedup/run` *(admin)*, `/entities/authors`, `/recommendations/papers`, `/recommendations/cosaves/{paper_id}`, `/trends`, `/admin/monitoring/scan` *(admin)*, `/admin/monitoring/alerts*` *(admin)*, `/analytics/dashboard` *(admin)*, `/analytics/drilldown` *(admin)*, `/analytics/departments` *(admin)*, `/analytics/trends` *(admin)*, `/analytics/network` *(admin)*, `/analytics/papers*` *(admin)*, `/admin/pipeline-health` *(admin)*, `/admin/audit-logs` *(admin)*, `/admin/users/{user_id}/profile` *(admin)*, `/admin/users/{user_id}/role` *(admin)*, `/admin/users/{user_id}/block` *(admin)*, `/admin/users/{user_id}/revoke-sessions` *(admin)*, `/evaluation/reports` *(admin)*, `/evaluation/run` *(admin)*
- **Social Network, DMs, Groups & Realtime (`social_and_messaging.py` — `57` HTTP + `1` WS):** `/users/{user_id}/profile`, `/users/me/profile`, `/users/me/avatar`, `/users/*/publications*`, `/users/{user_id}/network`, `/search/external*`, `/library/save-external`, `/friends*`, `/users/{user_id}/block`, `/messages/*`, `/groups*`, `/shares*`, `/notifications*`, and `WS /ws/realtime` (proxied through `/api/ws/realtime` on `:8501`).

---

## Troubleshooting

1. **LM Studio not reachable inside Docker:** Ensure LM Studio runs its OpenAI-compatible server on port `1234` with network access enabled, and keep `LM_STUDIO_BASE_URL=http://host.docker.internal:1234/v1`. When neither LM Studio nor `GEMINI_API_KEY` is active, retrieval-only (`POST /retrieve`) and deterministic intents continue working cleanly.
2. **`role = admin` required (`HTTP 403`):** Admin analytics (`/analytics/*`), monitoring (`/admin/monitoring/*`), user governance (`/admin/users/*`), `/dedup/run`, and `/evaluation/*` strictly require `role == "admin"` verified server-side.
3. **Frontend bundle updates not visible:** Run `cd frontend && npm run build && cd ..` before restarting/rebuilding the `ui` container (`docker compose up -d --build ui`).
4. **Empty vectors or stale mining tables:** Run `docker compose exec -T api research-pipeline build-mining` once after ingestion so HNSW search vectors, `dedup_clusters`, `paper_graph_metrics`, `paper_cosave_associations`, and `monitoring_alerts` stay current.
