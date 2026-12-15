"""F6 Recommendations: FP-Growth Co-Save Association Rules, Item-CF & Personalized Paper Recs."""

from __future__ import annotations

from collections import defaultdict
import math
from typing import Any

from mlxtend.frequent_patterns import association_rules, fpgrowth
from mlxtend.preprocessing import TransactionEncoder
import pandas as pd

from research_pipeline.db.seed_interests import INITIAL_INTERESTS


def compute_cosave_associations(
    transactions: list[list[int]],
    *,
    min_support: float = 0.025,
    top_k_per_item: int = 10,
) -> list[dict[str, Any]]:
    """Compute item-based CF (Jaccard/Cosine) + FP-Growth association rules over save baskets."""
    valid_baskets = [sorted(set(b)) for b in transactions if len(set(b)) >= 2]
    if not valid_baskets:
        return []

    n_baskets = len(valid_baskets)
    item_users: dict[int, set[int]] = defaultdict(set)
    co_counts: dict[tuple[int, int], int] = defaultdict(int)

    for u_idx, basket in enumerate(valid_baskets):
        for pid in basket:
            item_users[pid].add(u_idx)
        for i in range(len(basket)):
            a = basket[i]
            for j in range(i + 1, len(basket)):
                b = basket[j]
                co_counts[(a, b)] += 1
                co_counts[(b, a)] += 1

    # 1. FP-Growth frequent itemset mining -> pair association rules
    fp_lookup: dict[tuple[int, int], tuple[float, float, float]] = {}
    try:
        # Restrict FP-Growth to papers saved by at least 2 members so matrix stays compact & fast
        active_items = {pid for pid, users in item_users.items() if len(users) >= 3}
        fp_baskets = [[str(pid) for pid in b if pid in active_items] for b in valid_baskets]
        fp_baskets = [b for b in fp_baskets if len(b) >= 2]
        if fp_baskets:
            te = TransactionEncoder()
            arr = te.fit(fp_baskets).transform(fp_baskets)
            df = pd.DataFrame(arr, columns=te.columns_)
            freq = fpgrowth(df, min_support=min_support, use_colnames=True, max_len=2)
            if not freq.empty:
                rules = association_rules(freq, metric="confidence", min_threshold=0.05)
                for _, row in rules.iterrows():
                    ants = list(row["antecedents"])
                    cons = list(row["consequents"])
                    if len(ants) == 1 and len(cons) == 1:
                        src, dst = int(ants[0]), int(cons[0])
                        fp_lookup[(src, dst)] = (
                            float(row["support"]),
                            float(row["confidence"]),
                            float(row["lift"]),
                        )
    except Exception:
        fp_lookup = {}

    # 2. Item-based collaborative filtering (cosine + Jaccard + co-occurrence) enriched with FP-Growth metrics
    per_source: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for (src, dst), co_cnt in co_counts.items():
        if co_cnt < 2:
            continue
        u_src = len(item_users[src])
        u_dst = len(item_users[dst])
        union_cnt = max(1, u_src + u_dst - co_cnt)
        jaccard = co_cnt / union_cnt
        cosine_cf = co_cnt / max(1e-9, math.sqrt(u_src * u_dst))
        support = co_cnt / n_baskets
        confidence = co_cnt / max(1, u_src)
        lift = confidence / max(1e-9, u_dst / n_baskets)

        if (src, dst) in fp_lookup:
            sup_fp, conf_fp, lift_fp = fp_lookup[(src, dst)]
            method = "fp_growth+item_cf"
            support, confidence, lift = sup_fp, conf_fp, lift_fp
        else:
            method = "item_cf_cosine"

        per_source[src].append(
            {
                "source_paper_id": src,
                "target_paper_id": dst,
                "support": round(float(support), 6),
                "confidence": round(float(confidence), 6),
                "lift": round(float(lift), 4),
                "jaccard_cf": round(float(0.6 * cosine_cf + 0.4 * jaccard), 6),
                "co_count": int(co_cnt),
                "method": method,
            }
        )

    all_rows: list[dict[str, Any]] = []
    for src, rows in per_source.items():
        rows.sort(key=lambda r: (-r["jaccard_cf"], -r["lift"], -r["co_count"], r["target_paper_id"]))
        all_rows.extend(rows[:top_k_per_item])
    return all_rows


def rebuild_cosave_matrix(store: Any) -> dict[str, Any]:
    """Build save baskets from `library_saves` + `user_saved_items` and persist `paper_cosave_associations`."""
    with store._connect(with_vector=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT 'm_' || member_id::text AS actor_key, paper_id
                FROM library_saves
                WHERE paper_id IS NOT NULL
                UNION
                SELECT 'u_' || usi.user_id AS actor_key, uli.paper_id
                FROM user_saved_items usi
                INNER JOIN university_library_items uli ON uli.id = usi.library_item_id
                WHERE uli.paper_id IS NOT NULL
                """
            )
            baskets_map: dict[str, list[int]] = defaultdict(list)
            for row in cur.fetchall():
                baskets_map[str(row["actor_key"])].append(int(row["paper_id"]))

            rows = compute_cosave_associations(list(baskets_map.values()))
            cur.execute("DELETE FROM paper_cosave_associations")
            if rows:
                cur.executemany(
                    """
                    INSERT INTO paper_cosave_associations (
                        source_paper_id, target_paper_id, support, confidence, lift, jaccard_cf, co_count, method, updated_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, NOW())
                    """,
                    [
                        (
                            r["source_paper_id"],
                            r["target_paper_id"],
                            r["support"],
                            r["confidence"],
                            r["lift"],
                            r["jaccard_cf"],
                            r["co_count"],
                            r["method"],
                        )
                        for r in rows
                    ],
                )
        conn.commit()
    return {
        "baskets": len(baskets_map),
        "association_edges": len(rows),
    }


def _ensure_cosaves_built(store: Any) -> None:
    with store._connect(with_vector=False) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS cnt FROM paper_cosave_associations")
            cnt = int(cur.fetchone()["cnt"])
    if cnt == 0:
        rebuild_cosave_matrix(store)


def get_also_saved_papers(
    store: Any,
    paper_id: int,
    *,
    user_id: str | None = None,
    limit: int = 6,
) -> list[dict[str, Any]]:
    """Return 'Members who saved this also saved' items ordered by CF/FP-Growth scores."""
    _ensure_cosaves_built(store)
    with store._connect(with_vector=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    a.target_paper_id AS paper_id,
                    a.co_count,
                    a.confidence,
                    a.lift,
                    a.jaccard_cf,
                    a.method,
                    p.title,
                    p.authors,
                    p.published_year,
                    p.source,
                    p.page_count,
                    p.visibility,
                    p.owner_user_id,
                    (SELECT COUNT(*) FROM library_saves ls WHERE ls.paper_id = p.id) AS save_count
                FROM paper_cosave_associations a
                INNER JOIN papers p ON p.id = a.target_paper_id
                WHERE a.source_paper_id = %s
                  AND (
                    p.visibility = 'public'
                    OR (CAST(%s AS TEXT) IS NOT NULL AND p.owner_user_id = CAST(%s AS TEXT))
                  )
                ORDER BY a.jaccard_cf DESC, a.lift DESC, a.co_count DESC
                LIMIT %s
                """,
                (paper_id, user_id, user_id, limit),
            )
            return [dict(r) for r in cur.fetchall()]


def recommend_papers_for_user(
    store: Any,
    *,
    user_id: str | None,
    limit: int = 12,
) -> dict[str, Any]:
    """Recommend papers combining explicit interests, learned behavioral scores, co-save CF, PageRank & cold-start."""
    _ensure_cosaves_built(store)
    kw_by_interest = {it.slug: it.keywords for it in INITIAL_INTERESTS}

    with store._connect(with_vector=False) as conn:
        with conn.cursor() as cur:
            interest_terms: dict[str, float] = {}
            saved_paper_ids: set[int] = set()
            user_dept: str | None = None

            if user_id:
                cur.execute("SELECT department FROM user_profiles WHERE user_id = %s", (user_id,))
                prof = cur.fetchone()
                user_dept = str(prof["department"]).upper() if prof and prof.get("department") else None

                cur.execute(
                    """
                    SELECT i.slug, COALESCE(s.total_score, ui.weight, 2.0) AS w
                    FROM user_interests ui
                    INNER JOIN interests i ON i.id = ui.interest_id
                    LEFT JOIN user_interest_scores s ON s.user_id = ui.user_id AND s.interest_id = ui.interest_id
                    WHERE ui.user_id = %s
                    """,
                    (user_id,),
                )
                for r in cur.fetchall():
                    for kw in kw_by_interest.get(str(r["slug"]), ()):
                        interest_terms[kw.lower()] = max(interest_terms.get(kw.lower(), 0.0), float(r["w"]))

                cur.execute("SELECT topic FROM user_followed_topics WHERE user_id = %s", (user_id,))
                for r in cur.fetchall():
                    interest_terms[str(r["topic"]).lower()] = max(interest_terms.get(str(r["topic"]).lower(), 0.0), 3.0)

                cur.execute(
                    """
                    SELECT DISTINCT uli.paper_id
                    FROM user_saved_items usi
                    INNER JOIN university_library_items uli ON uli.id = usi.library_item_id
                    WHERE usi.user_id = %s AND uli.paper_id IS NOT NULL
                    """,
                    (user_id,),
                )
                saved_paper_ids = {int(r["paper_id"]) for r in cur.fetchall()}

            # Collaborative filtering boost from co-saves on user's saved papers
            cf_boost: dict[int, float] = {}
            if saved_paper_ids:
                cur.execute(
                    """
                    SELECT target_paper_id, MAX(jaccard_cf) AS score
                    FROM paper_cosave_associations
                    WHERE source_paper_id = ANY(%s)
                    GROUP BY target_paper_id
                    """,
                    (list(saved_paper_ids),),
                )
                for r in cur.fetchall():
                    cf_boost[int(r["target_paper_id"])] = float(r["score"])

            cur.execute(
                """
                SELECT
                    p.id, p.title, p.authors, p.abstract, p.source, p.doi, p.arxiv_id, p.openalex_id,
                    p.published_year, p.page_count, p.pdf_path, p.visibility,
                    COALESCE(pgm.pagerank, 0.0) AS pagerank,
                    COALESCE(pgm.in_degree, 0) AS citation_count,
                    (SELECT COUNT(*) FROM library_saves ls WHERE ls.paper_id = p.id) AS save_count
                FROM papers p
                LEFT JOIN paper_graph_metrics pgm ON pgm.paper_id = p.id
                WHERE p.visibility = 'public' AND p.processing_status = 'processed'
                ORDER BY save_count DESC, COALESCE(pgm.pagerank, 0.0) DESC, p.id DESC
                LIMIT 600
                """
            )
            candidates = list(cur.fetchall())

    is_cold_start = not saved_paper_ids and not interest_terms
    max_saves = max((int(c["save_count"]) for c in candidates), default=1) or 1

    scored: list[dict[str, Any]] = []
    for c in candidates:
        pid = int(c["id"])
        if pid in saved_paper_ids:
            continue
        blob = f"{c['title']} {c.get('abstract') or ''}".lower()
        topic_score = 0.0
        matched_kws: list[str] = []
        if interest_terms:
            raw_sum = 0.0
            for kw, w in interest_terms.items():
                if kw in blob:
                    raw_sum += w
                    matched_kws.append(kw)
            topic_score = min(1.0, raw_sum / 6.0)

        dept_hit = 1.0 if (user_dept and f"/library/{user_dept}/" in str(c.get("pdf_path") or "").upper()) else 0.0
        pop_norm = math.log1p(int(c["save_count"])) / math.log1p(max_saves)
        pr = float(c.get("pagerank") or 0.0)
        cf = cf_boost.get(pid, 0.0)

        if is_cold_start:
            rec_score = 0.45 * pop_norm + 0.35 * pr + 0.20 * dept_hit
            reason = f"{user_dept} popular paper" if dept_hit else "Highly saved & cited campus paper"
        else:
            rec_score = 0.38 * topic_score + 0.28 * cf + 0.16 * pop_norm + 0.10 * pr + 0.08 * dept_hit
            parts = []
            if matched_kws:
                parts.append(f"Matches: {', '.join(matched_kws[:2])}")
            if cf > 0.05:
                parts.append("Co-saved by peers with similar library")
            if not parts and dept_hit:
                parts.append(f"{user_dept} core literature")
            if not parts:
                parts.append("Popular across XYZ University Library")
            reason = " · ".join(parts[:2])

        scored.append(
            {
                "paper_id": pid,
                "title": c["title"],
                "authors": list(c.get("authors") or []),
                "abstract": c.get("abstract") or "",
                "source": c["source"],
                "published_year": c.get("published_year"),
                "page_count": int(c.get("page_count") or 0),
                "save_count": int(c["save_count"]),
                "pagerank": round(pr, 4),
                "citation_count": int(c.get("citation_count") or 0),
                "recommendation_score": round(rec_score, 4),
                "reason": reason,
            }
        )

    scored.sort(key=lambda x: (-x["recommendation_score"], -x["save_count"], x["paper_id"]))
    return {
        "cold_start": is_cold_start,
        "items": scored[:limit],
    }
