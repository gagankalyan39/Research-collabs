"""Idempotent seeding of the 16 Chanakya Research Commons interests, weights, and sequences."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any

import psycopg
from psycopg.types.json import Jsonb


@dataclass(frozen=True, slots=True)
class InterestSeed:
    slug: str
    name: str
    description: str
    keywords: tuple[str, ...]
    sort_order: int


INITIAL_INTERESTS: tuple[InterestSeed, ...] = (
    InterestSeed(
        slug="artificial-intelligence",
        name="Artificial Intelligence",
        description="Reasoning systems, planning, autonomous agents, and foundation AI principles.",
        keywords=("artificial intelligence", "ai", "agentic", "reasoning", "autonomous", "search", "cse", "planning"),
        sort_order=1,
    ),
    InterestSeed(
        slug="machine-learning",
        name="Machine Learning",
        description="Statistical learning, generalization, feature engineering, optimization, and evaluation.",
        keywords=("machine learning", "ml", "classification", "clustering", "optimization", "regression", "supervised", "causal"),
        sort_order=2,
    ),
    InterestSeed(
        slug="rag-and-llms",
        name="RAG and LLMs",
        description="Retrieval-augmented generation, vector indexing, prompt grounding, and citation verification.",
        keywords=("rag", "llm", "retrieval", "augmented", "language model", "vector", "hnsw", "pgvector", "dense retrieval", "semantic search"),
        sort_order=3,
    ),
    InterestSeed(
        slug="deep-learning",
        name="Deep Learning",
        description="Neural architectures, attention mechanisms, representation learning, and training dynamics.",
        keywords=("deep learning", "neural", "transformer", "attention", "backpropagation", "physics-informed", "quantum neural", "resnet"),
        sort_order=4,
    ),
    InterestSeed(
        slug="natural-language-processing",
        name="Natural Language Processing",
        description="Text understanding, tokenization, semantic similarity, summarization, and dialogue systems.",
        keywords=("nlp", "natural language", "text", "summarization", "token", "entity resolution", "discourse", "parsing"),
        sort_order=5,
    ),
    InterestSeed(
        slug="computer-vision",
        name="Computer Vision",
        description="Image understanding, multimodal perception, detection, segmentation, and visual localization.",
        keywords=("computer vision", "vision", "image", "visual", "multimodal", "slam", "object detection", "segmentation"),
        sort_order=6,
    ),
    InterestSeed(
        slug="cybersecurity",
        name="Cybersecurity",
        description="Privacy preservation, anomaly detection, adversarial robustness, cryptography, and zero-trust.",
        keywords=("cybersecurity", "security", "privacy", "differential privacy", "anomaly", "intrusion", "cyb", "encryption", "zero-trust"),
        sort_order=7,
    ),
    InterestSeed(
        slug="generative-ai",
        name="Generative AI",
        description="Diffusion models, synthetic generation, controllable synthesis, and generative evaluation.",
        keywords=("generative", "diffusion", "synthesis", "generation", "autoregressive", "multimodal"),
        sort_order=8,
    ),
    InterestSeed(
        slug="healthcare-technology",
        name="Healthcare Technology",
        description="Biomedical signal analysis, clinical ML, medical imaging, ECG/EEG diagnostics, and health informatics.",
        keywords=("healthcare", "medical", "clinical", "biomedical", "eeg", "ecg", "health", "diagnosis", "patient"),
        sort_order=9,
    ),
    InterestSeed(
        slug="data-science",
        name="Data Science",
        description="Data mining, lakehouses, record linkage, collaborative filtering, trend analytics, and graph mining.",
        keywords=("data science", "data mining", "dmw", "warehouse", "lakehouse", "graph mining", "recommender", "collaborative filtering", "analytics", "fraud", "eco"),
        sort_order=10,
    ),
    InterestSeed(
        slug="robotics",
        name="Robotics",
        description="SLAM, manipulation, motion planning, autonomous vehicles, and sim-to-real control.",
        keywords=("robotics", "robot", "rob", "slam", "manipulation", "navigation", "control", "kinematics", "autonomous"),
        sort_order=11,
    ),
    InterestSeed(
        slug="blockchain",
        name="Blockchain",
        description="Distributed ledgers, consensus protocols, Byzantine fault tolerance, and smart contracts.",
        keywords=("blockchain", "consensus", "byzantine", "distributed", "ledger", "decentralized", "cryptographic", "auditability"),
        sort_order=12,
    ),
    InterestSeed(
        slug="cloud-computing",
        name="Cloud Computing",
        description="Distributed infrastructure, serverless orchestration, elastic serving, and fault-tolerant systems.",
        keywords=("cloud", "distributed systems", "federated", "serving", "cluster", "latency", "kubernetes", "edge-cloud"),
        sort_order=13,
    ),
    InterestSeed(
        slug="iot",
        name="IoT",
        description="Edge AI hardware, neural accelerators, quantization, wireless sensor networks, and embedded systems.",
        keywords=("iot", "sensor", "edge", "ece", "wireless", "quantization", "fpga", "accelerator", "embedded"),
        sort_order=14,
    ),
    InterestSeed(
        slug="bioinformatics",
        name="Bioinformatics",
        description="Protein structure prediction, molecular docking, single-cell genomics, and computational biology.",
        keywords=("bioinformatics", "bio", "protein", "genomics", "molecular", "docking", "rna", "drug discovery", "peptide"),
        sort_order=15,
    ),
    InterestSeed(
        slug="agriculture-technology",
        name="Agriculture Technology",
        description="Precision farming, crop disease vision, soil/climate IoT monitoring, and sustainable yield analytics.",
        keywords=("agriculture", "agritech", "crop", "soil", "irrigation", "yield", "farming", "plant", "remote sensing"),
        sort_order=16,
    ),
)

DEFAULT_RECOMMENDATION_WEIGHTS: dict[str, float] = {
    "weight_onboarding_interest": 2.0,
    "weight_view": 1.0,
    "weight_meaningful_read": 2.0,
    "weight_upvote": 4.0,
    "weight_save": 5.0,
    "weight_comment": 3.0,
    "weight_share": 4.0,
    "weight_follow": 3.0,
    "weight_hide": -5.0,
    "weight_report": -8.0,
    "alpha_explicit": 0.28,
    "alpha_behavioral": 0.24,
    "alpha_topic_similarity": 0.14,
    "alpha_popularity": 0.12,
    "alpha_freshness": 0.12,
    "alpha_following": 0.10,
    "alpha_diversity_penalty": 0.12,
}

_DEPT_FALLBACK_SLUGS: dict[str, tuple[str, ...]] = {
    "CSE": ("artificial-intelligence", "rag-and-llms", "machine-learning"),
    "DMW": ("data-science", "rag-and-llms", "machine-learning"),
    "CYB": ("cybersecurity", "cloud-computing", "blockchain"),
    "ROB": ("robotics", "computer-vision", "artificial-intelligence"),
    "ECE": ("iot", "healthcare-technology", "deep-learning"),
    "BIO": ("bioinformatics", "healthcare-technology", "machine-learning"),
    "PHY": ("deep-learning", "machine-learning", "artificial-intelligence"),
    "ECO": ("data-science", "machine-learning", "blockchain"),
}


def match_interest_slugs_for_text(
    title: str = "",
    body: str = "",
    tags: list[str] | None = None,
    department: str | None = None,
    *,
    limit: int = 3,
) -> list[tuple[str, float]]:
    """Map arbitrary post/member text cleanly onto canonical interest slugs + relevance scores."""
    haystack = " ".join([title or "", body or "", " ".join(tags or []), department or ""]).lower()
    scores: list[tuple[str, float]] = []
    for item in INITIAL_INTERESTS:
        hits = 0
        for kw in item.keywords:
            if re.search(rf"\b{re.escape(kw.lower())}\b", haystack):
                hits += 1
        if hits > 0:
            scores.append((item.slug, min(1.0, 0.45 + 0.2 * hits)))

    scores.sort(key=lambda pair: pair[1], reverse=True)
    if not scores:
        dept_code = (department or "").strip().upper()
        fallbacks = _DEPT_FALLBACK_SLUGS.get(dept_code, ("artificial-intelligence", "data-science"))
        return [(slug, 0.6) for slug in fallbacks[:limit]]
    return scores[:limit]


def seed_interests(cur: psycopg.Cursor[Any]) -> dict[str, int]:
    """Idempotently upsert the exact 16 initial interests and return `slug -> id` mapping."""
    slug_to_id: dict[str, int] = {}
    for item in INITIAL_INTERESTS:
        cur.execute(
            """
            INSERT INTO interests (slug, name, description, keywords, sort_order)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (slug) DO UPDATE SET
                name = EXCLUDED.name,
                description = EXCLUDED.description,
                keywords = EXCLUDED.keywords,
                sort_order = EXCLUDED.sort_order
            RETURNING id
            """,
            (item.slug, item.name, item.description, Jsonb(list(item.keywords)), item.sort_order),
        )
        slug_to_id[item.slug] = int(cur.fetchone()["id"])
    return slug_to_id


def backfill_post_interests(cur: psycopg.Cursor[Any], slug_to_id: dict[str, int] | None = None) -> int:
    """Populate `post_interests` for existing posts that have no assigned interests yet."""
    if slug_to_id is None:
        cur.execute("SELECT id, slug FROM interests")
        slug_to_id = {str(r["slug"]): int(r["id"]) for r in cur.fetchall()}

    cur.execute(
        """
        SELECT p.id, p.title, p.body, p.tags, p.department
        FROM university_posts p
        WHERE NOT EXISTS (
            SELECT 1 FROM post_interests pi WHERE pi.post_id = p.id
        )
        """
    )
    missing = list(cur.fetchall())
    if not missing:
        return 0

    rows: list[tuple[int, int, float]] = []
    for post in missing:
        matches = match_interest_slugs_for_text(
            title=str(post.get("title") or ""),
            body=str(post.get("body") or ""),
            tags=list(post.get("tags") or []),
            department=str(post.get("department") or ""),
        )
        for slug, rel in matches:
            iid = slug_to_id.get(slug)
            if iid is not None:
                rows.append((int(post["id"]), iid, float(rel)))

    if rows:
        cur.executemany(
            """
            INSERT INTO post_interests (post_id, interest_id, relevance)
            VALUES (%s, %s, %s)
            ON CONFLICT (post_id, interest_id) DO NOTHING
            """,
            rows,
        )
    return len(rows)


def ensure_default_recommendation_settings(cur: psycopg.Cursor[Any]) -> None:
    """Seed the global default `recommendation_settings` row if missing."""
    cur.execute("SELECT id FROM recommendation_settings WHERE user_id IS NULL LIMIT 1")
    if cur.fetchone():
        return
    cols = ", ".join(DEFAULT_RECOMMENDATION_WEIGHTS.keys())
    placeholders = ", ".join(["%s"] * len(DEFAULT_RECOMMENDATION_WEIGHTS))
    cur.execute(
        f"INSERT INTO recommendation_settings (user_id, {cols}) VALUES (NULL, {placeholders})",
        tuple(DEFAULT_RECOMMENDATION_WEIGHTS.values()),
    )


def sync_commons_sequences(cur: psycopg.Cursor[Any]) -> None:
    """Ensure integer serial sequences on seeded commons tables stay above max(id)."""
    for table, seq_name in (
        ("university_members", "university_members_id_seq"),
        ("university_posts", "university_posts_id_seq"),
        ("university_comments", "university_comments_id_seq"),
        ("library_saves", "library_saves_id_seq"),
        ("activity_events", "activity_events_id_seq"),
    ):
        cur.execute(
            f"""
            CREATE SEQUENCE IF NOT EXISTS {seq_name};
            ALTER TABLE {table} ALTER COLUMN id SET DEFAULT nextval('{seq_name}');
            SELECT setval('{seq_name}', GREATEST(COALESCE((SELECT MAX(id) FROM {table}), 0), 1), (SELECT COUNT(*) > 0 FROM {table}));
            """
        )


_AGRICULTURE_SEED_POSTS: tuple[dict[str, Any], ...] = (
    {
        "title": "IoT Soil Moisture & Micro-Climate Irrigation Scheduling with Edge ML",
        "department": "ECE",
        "body": "Deploying quantized TinyML evapotranspiration forecasting across multi-depth capacitive soil moisture nodes in semi-arid Karnataka farms to reduce irrigation water waste by 28%.",
        "tags": ["agriculture", "iot", "edge-ai", "soil"],
        "upvotes": 24,
    },
    {
        "title": "Hyperspectral Crop Disease Early Detection Using Lightweight Vision Transformers",
        "department": "ROB",
        "body": "Comparing UAV multispectral NDVI reflectance features against distilled ViT classifiers for early rust and blight detection across smallholder paddy and ragi plots.",
        "tags": ["agriculture", "computer-vision", "crop-disease", "agritech"],
        "upvotes": 31,
    },
    {
        "title": "RAG Assistant for Vernacular Agronomy Advisories & Soil Health Cards",
        "department": "CSE",
        "body": "Grounding crop nutrient recommendations in regional agricultural extension PDFs using hybrid pgvector + BM25 citation verification for trustworthy farmer decision support.",
        "tags": ["agriculture", "agritech", "rag", "soil"],
        "upvotes": 27,
    },
    {
        "title": "Autonomous Yield Estimation & Orchard Canopy Mapping with Agri-Drones",
        "department": "ROB",
        "body": "Fusing LiDAR canopy density point clouds with RGB fruit-count regressors under orchard occlusion and variable solar illumination.",
        "tags": ["agriculture", "robotics", "yield", "farming"],
        "upvotes": 22,
    },
    {
        "title": "Crop Pest Genome Surveillance & Bioinformatics Markers for Drought Resilience",
        "department": "BIO",
        "body": "Identifying drought-response genomic loci in pearl millet using multi-environment GWAS pipelines and explainable gradient boosted trait predictors.",
        "tags": ["agriculture", "bioinformatics", "genomics", "farming"],
        "upvotes": 19,
    },
)


def sanitize_commons_feed(cur: psycopg.Cursor[Any], slug_to_id: dict[str, int]) -> dict[str, int]:
    """Soft-hide planted spam promo/duplicate clones and ensure Agriculture Technology coverage."""
    # 1. Soft-hide DMW synthetic spam accounts' promo posts so live feeds stay clean & academic.
    cur.execute(
        """
        UPDATE university_posts p
        SET is_deleted = TRUE
        WHERE p.is_deleted = FALSE
          AND (
            LOWER(p.title) LIKE 'urgent promo%%'
            OR LOWER(p.title) LIKE 'free crypto%%'
            OR LOWER(p.title) LIKE 'get 1000 followers fast%%'
            OR LOWER(p.body) LIKE '%%http://spam%%'
            OR EXISTS (
                SELECT 1 FROM university_members m
                WHERE m.id = p.author_id AND LOWER(m.email) LIKE 'promo.acct%%'
            )
          )
        """
    )
    spam_hidden = cur.rowcount or 0

    # 2. Collapse cloned 'Trending discussion on ... benchmarks' posts, keeping the highest-upvoted one per title.
    cur.execute(
        """
        WITH ranked AS (
            SELECT
                id,
                ROW_NUMBER() OVER (PARTITION BY title ORDER BY upvotes DESC, id DESC) AS rn
            FROM university_posts
            WHERE is_deleted = FALSE
              AND title LIKE 'Trending discussion on %% benchmarks'
        )
        UPDATE university_posts p
        SET is_deleted = TRUE
        FROM ranked r
        WHERE p.id = r.id AND r.rn > 1
        """
    )
    clones_hidden = cur.rowcount or 0

    # 3. Ensure Agriculture Technology has real seeded posts when missing.
    ag_added = 0
    ag_id = slug_to_id.get("agriculture-technology")
    if ag_id is not None:
        cur.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM post_interests pi
            INNER JOIN university_posts p ON p.id = pi.post_id
            WHERE pi.interest_id = %s AND p.is_deleted = FALSE
            """,
            (ag_id,),
        )
        existing_ag = int(cur.fetchone()["cnt"])
        if existing_ag < 3:
            cur.execute(
                """
                SELECT id FROM university_members
                WHERE LOWER(email) NOT LIKE 'promo.acct%%'
                ORDER BY id ASC
                LIMIT 10
                """
            )
            member_ids = [int(r["id"]) for r in cur.fetchall()]
            if member_ids:
                for idx, spec in enumerate(_AGRICULTURE_SEED_POSTS):
                    cur.execute(
                        "SELECT id FROM university_posts WHERE title = %s LIMIT 1",
                        (spec["title"],),
                    )
                    if cur.fetchone():
                        continue
                    author_id = member_ids[idx % len(member_ids)]
                    cur.execute(
                        """
                        INSERT INTO university_posts (
                            author_id, department, title, body, tags, upvotes, created_at, updated_at
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, NOW() - (%s || ' hours')::interval, NOW())
                        RETURNING id
                        """,
                        (
                            author_id,
                            spec["department"],
                            spec["title"],
                            spec["body"],
                            Jsonb(spec["tags"]),
                            spec["upvotes"],
                            (idx + 1) * 6,
                        ),
                    )
                    new_pid = int(cur.fetchone()["id"])
                    cur.execute(
                        "INSERT INTO post_interests (post_id, interest_id, relevance) VALUES (%s, %s, 1.0) ON CONFLICT DO NOTHING",
                        (new_pid, ag_id),
                    )
                    for slug, rel in match_interest_slugs_for_text(
                        title=spec["title"],
                        body=spec["body"],
                        tags=spec["tags"],
                        department=spec["department"],
                    ):
                        iid = slug_to_id.get(slug)
                        if iid is not None:
                            cur.execute(
                                "INSERT INTO post_interests (post_id, interest_id, relevance) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                                (new_pid, iid, float(rel)),
                            )
                    ag_added += 1

    return {"spam_hidden": spam_hidden, "clones_hidden": clones_hidden, "ag_added": ag_added}


def seed_commons_platform(database_url: str) -> dict[str, int]:
    """Run idempotent seeding for interests, post-interest links, default weights & sequences."""
    with psycopg.connect(database_url, row_factory=psycopg.rows.dict_row) as conn:
        with conn.cursor() as cur:
            slug_to_id = seed_interests(cur)
            ensure_default_recommendation_settings(cur)
            sync_commons_sequences(cur)
            san = sanitize_commons_feed(cur, slug_to_id)
            linked = backfill_post_interests(cur, slug_to_id)
        conn.commit()
    return {"interests": len(slug_to_id), "post_interest_links_added": linked, **san}
