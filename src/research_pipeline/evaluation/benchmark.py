"""Reproducible quantitative evaluation benchmark suite for Chanakya Research Commons (Section 13)."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import json
import math
from pathlib import Path
from typing import Any

from research_pipeline.config import Settings
from research_pipeline.mining.dedup_and_entities import (
    deduplicate_catalog_records,
    normalize_doi,
    normalize_title,
    resolve_author_entities,
)
from research_pipeline.mining.recommendations import compute_cosave_associations
from research_pipeline.mining.trends_and_monitoring import (
    detect_spam_accounts_and_posts,
    detect_topic_spikes_from_events,
)
from research_pipeline.mining.unified_search import UnifiedSearchService
from research_pipeline.rag.context import verify_and_clean_citations
from research_pipeline.rag.intent import detect_intent


def _dcg(relevances: list[float]) -> float:
    return sum((rel / math.log2(idx + 2)) for idx, rel in enumerate(relevances) if rel > 0)


def _ndcg_at_k(ranked_ids: list[Any], relevant_ids: set[Any], k: int = 5) -> float:
    if not relevant_ids:
        return 0.0
    rels = [1.0 if rid in relevant_ids else 0.0 for rid in ranked_ids[:k]]
    dcg = _dcg(rels)
    ideal_count = min(k, len(relevant_ids))
    idcg = _dcg([1.0] * ideal_count)
    return (dcg / idcg) if idcg > 0 else 0.0


def _precision_recall_at_k(ranked_ids: list[Any], relevant_ids: set[Any], k: int = 5) -> tuple[float, float]:
    top = ranked_ids[:k]
    hits = sum(1 for x in top if x in relevant_ids)
    prec = hits / max(1, len(top)) if top else 0.0
    rec = hits / len(relevant_ids) if relevant_ids else 0.0
    return prec, rec


def _reciprocal_rank(ranked_ids: list[Any], relevant_ids: set[Any]) -> float:
    for idx, x in enumerate(ranked_ids, start=1):
        if x in relevant_ids:
            return 1.0 / idx
    return 0.0


def evaluate_unified_search(store: Any, embedder: Any, *, k: int = 5) -> dict[str, Any]:
    """Compare Hybrid+PageRank search against Keyword-only and Semantic-only baselines on live corpus."""
    topic_queries = [
        ("retrieval augmented generation", "retrieval"),
        ("graph neural network", "graph neural"),
        ("differential privacy", "differential privacy"),
        ("federated learning", "federated learning"),
        ("reinforcement learning robotics", "robotics"),
        ("entity resolution record linkage", "entity resolution"),
        ("locality sensitive hashing minhash", "hashing"),
        ("transformer attention mechanism", "transformer"),
        ("recommender systems collaborative filtering", "recommender"),
        ("anomaly detection time series", "anomaly detection"),
    ]
    with store._connect(with_vector=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, title, COALESCE(abstract, '') AS abstract, extra_metadata
                FROM papers
                WHERE visibility = 'public'
                """
            )
            papers = list(cur.fetchall())

    svc = UnifiedSearchService(store, embedder)
    eval_cases: list[tuple[str, set[int]]] = []
    for query_text, phrase in topic_queries:
        rel_ids: set[int] = set()
        for p in papers:
            blob = f"{p['title']} {p['abstract']} {json.dumps(p.get('extra_metadata') or {})}".lower()
            if phrase in blob or all(tok in blob for tok in phrase.split()):
                rel_ids.add(int(p["id"]))
        if rel_ids:
            eval_cases.append((query_text, rel_ids))

    if not eval_cases:
        return {"status": "insufficient_corpus", "queries_evaluated": 0}

    metrics_by_mode: dict[str, dict[str, float]] = {}
    for mode in ("keyword", "semantic", "hybrid"):
        p_sum = r_sum = mrr_sum = ndcg_sum = 0.0
        for q_text, rel_ids in eval_cases:
            res = svc.search(
                query=q_text,
                user_id=None,
                mode=mode,
                content_type="library",
                limit=max(10, k),
                record_history=False,
            )
            ranked = [int(it["paper_id"]) for it in (res["panels"]["library"]["items"] or []) if it.get("paper_id")]
            p_k, r_k = _precision_recall_at_k(ranked, rel_ids, k=k)
            p_sum += p_k
            r_sum += r_k
            mrr_sum += _reciprocal_rank(ranked, rel_ids)
            ndcg_sum += _ndcg_at_k(ranked, rel_ids, k=k)
        n = len(eval_cases)
        metrics_by_mode[mode] = {
            f"precision_at_{k}": round(p_sum / n, 4),
            f"recall_at_{k}": round(r_sum / n, 4),
            "mrr": round(mrr_sum / n, 4),
            f"ndcg_at_{k}": round(ndcg_sum / n, 4),
        }

    return {
        "queries_evaluated": len(eval_cases),
        "public_papers_indexed": len(papers),
        "baseline_keyword": metrics_by_mode["keyword"],
        "baseline_semantic": metrics_by_mode["semantic"],
        "hybrid_with_pagerank": metrics_by_mode["hybrid"],
    }


def evaluate_deduplication(store: Any, ground_truth: dict[str, Any]) -> dict[str, Any]:
    """Evaluate MinHash+LSH+ID deduplication vs exact DOI/title baseline on planted duplicates."""
    dup_truth = ground_truth.get("duplicate_papers") or []
    with store._connect(with_vector=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT record_id, source, title, authors, abstract, doi, arxiv_id, openalex_id
                FROM external_catalog_records
                """
            )
            ext_records = [dict(r) for r in cur.fetchall()]

    if not ext_records or not dup_truth:
        return {"status": "insufficient_data"}

    id_by_sha: dict[str, list[str]] = defaultdict(list)
    by_rec_id = {str(r["record_id"]): r for r in ext_records}
    truth_pairs: set[tuple[str, str]] = set()
    truth_rids: set[str] = set()
    for d in dup_truth:
        a = str(d.get("canonical_record_id") or "")
        b = str(d.get("duplicate_record_id") or "")
        if a in by_rec_id and b in by_rec_id:
            pair = (min(a, b), max(a, b))
            truth_pairs.add(pair)
            truth_rids.update([a, b])

    if not truth_pairs:
        return {"status": "no_matching_record_ids"}

    # Baseline: Exact normalized title OR exact DOI match only
    exact_groups: dict[str, list[str]] = defaultdict(list)
    for r in ext_records:
        rid = str(r["record_id"])
        doi = normalize_doi(r.get("doi"))
        nt = normalize_title(r.get("title"))
        if doi:
            exact_groups[f"doi:{doi}"].append(rid)
        elif nt:
            exact_groups[f"t:{nt}"].append(rid)
    exact_pairs: set[tuple[str, str]] = set()
    for rids in exact_groups.values():
        if len(rids) > 1:
            for i in range(len(rids)):
                for j in range(i + 1, len(rids)):
                    p = (min(rids[i], rids[j]), max(rids[i], rids[j]))
                    if p[0] in truth_rids or p[1] in truth_rids:
                        exact_pairs.add(p)

    # Proposed system: MinHash + LSH + DOI + arXiv + Title similarity
    _, _, pred_pairs_raw = deduplicate_catalog_records(ext_records)
    pred_pairs = {
        (min(a, b), max(a, b))
        for a, b, _ in pred_pairs_raw
        if a in truth_rids or b in truth_rids
    }

    def _prf(pred: set[tuple[str, str]], gold: set[tuple[str, str]]) -> dict[str, Any]:
        tp = len(pred & gold)
        fp = len(pred - gold)
        fn = len(gold - pred)
        prec = tp / max(1, tp + fp)
        rec = tp / max(1, tp + fn)
        f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
        return {
            "precision": round(prec, 4),
            "recall": round(rec, 4),
            "f1": round(f1, 4),
            "tp": tp,
            "fp": fp,
            "fn": fn,
        }

    return {
        "planted_duplicate_pairs": len(truth_pairs),
        "external_records_evaluated": len(ext_records),
        "baseline_exact_match": _prf(exact_pairs, truth_pairs),
        "minhash_lsh_plus_identifiers": _prf(pred_pairs, truth_pairs),
    }


def evaluate_author_resolution_and_matching(store: Any, ground_truth: dict[str, Any], *, k: int = 5) -> dict[str, Any]:
    """Evaluate Author Entity Resolution + Researcher Matching vs Popularity baseline."""
    with store._connect(with_vector=False) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id, paper_id, paper_sha256, observed_name, source, variant_group FROM author_mentions")
            mentions = [{**dict(r), "mention_uid": f"am_{int(r['id'])}"} for r in cur.fetchall()]
            cur.execute(
                """
                SELECT m.id, m.department, m.interests, m.bio,
                       (SELECT COUNT(*) FROM member_follows mf WHERE mf.followee_id = m.id) AS followers_count
                FROM university_members m
                WHERE LOWER(m.email) NOT LIKE 'promo.acct%%'
                """
            )
            members = [dict(r) for r in cur.fetchall()]
            cur.execute("SELECT follower_id, followee_id FROM member_follows")
            follows = list(cur.fetchall())

    # 1. Author resolution evaluation (+ explicit negative ambiguity check)
    entities = resolve_author_entities(mentions)
    ent_by_variant_group: dict[str, set[str]] = defaultdict(set)
    for e in entities:
        for v in e.get("variant_names") or []:
            ent_by_variant_group[str(v)].add(e["entity_id"])

    groups_gt = ground_truth.get("author_name_variants") or []
    grouped_cleanly = 0
    for g in groups_gt:
        variants = list(g.get("variants") or [])
        entity_ids = {eid for v in variants for eid in ent_by_variant_group.get(v, set())}
        if len(entity_ids) == 1:
            grouped_cleanly += 1

    # Negative check: two different researchers sharing surname must NOT merge
    neg_entities = resolve_author_entities(
        [
            {"mention_uid": "n1", "paper_sha256": "p_ai", "observed_name": "Ananya Sharma", "source": "arxiv"},
            {"mention_uid": "n2", "paper_sha256": "p_bio", "observed_name": "Bikram Sharma", "source": "openalex"},
            {"mention_uid": "n3", "paper_sha256": "p_nlp", "observed_name": "R. K. Verma", "source": "arxiv"},
            {"mention_uid": "n4", "paper_sha256": "p_rob", "observed_name": "R. P. Verma", "source": "openalex"},
        ]
    )
    non_collision_passed = len(neg_entities) == 4

    # 2. Researcher matching evaluation (against held-out follows)
    followees_by_member: dict[int, set[int]] = defaultdict(set)
    for f in follows:
        followees_by_member[int(f["follower_id"])].add(int(f["followee_id"]))

    pop_ranked = [int(m["id"]) for m in sorted(members, key=lambda x: -int(x["followers_count"]))]
    eval_members = [m for m in members if len(followees_by_member.get(int(m["id"]), set())) >= 3][:30]
    aff_p = aff_r = pop_p = pop_r = 0.0
    for u in eval_members:
        uid = int(u["id"])
        gold = followees_by_member[uid]
        u_terms = {str(t).lower() for t in (u.get("interests") or [])}
        u_dept = str(u.get("department") or "").upper()
        scored: list[tuple[float, int]] = []
        for cand in members:
            cid = int(cand["id"])
            if cid == uid:
                continue
            c_terms = {str(t).lower() for t in (cand.get("interests") or [])}
            overlap = len(u_terms & c_terms)
            dept_m = 1.0 if str(cand.get("department") or "").upper() == u_dept else 0.0
            score = overlap * 2.0 + dept_m * 1.5 + math.log1p(int(cand["followers_count"])) * 0.35
            scored.append((score, cid))
        scored.sort(reverse=True)
        aff_ranked = [cid for _, cid in scored]
        p1, r1 = _precision_recall_at_k(aff_ranked, gold, k=k)
        p2, r2 = _precision_recall_at_k([cid for cid in pop_ranked if cid != uid], gold, k=k)
        aff_p += p1
        aff_r += r1
        pop_p += p2
        pop_r += r2

    n_m = max(1, len(eval_members))
    return {
        "author_entity_resolution": {
            "variant_groups_evaluated": len(groups_gt),
            "clusters_merged_cleanly": grouped_cleanly,
            "cluster_recall": round(grouped_cleanly / max(1, len(groups_gt)), 4),
            "negative_non_collision_passed": non_collision_passed,
        },
        "researcher_matching": {
            "members_evaluated": len(eval_members),
            "baseline_popularity": {f"precision_at_{k}": round(pop_p / n_m, 4), f"recall_at_{k}": round(pop_r / n_m, 4)},
            "affinity_matching": {f"precision_at_{k}": round(aff_p / n_m, 4), f"recall_at_{k}": round(aff_r / n_m, 4)},
        },
    }


def evaluate_recommendations(store: Any, *, k: int = 5) -> dict[str, Any]:
    """Temporal holdout (80/20 per active member) evaluating Co-save CF + Dept Affinity vs Popularity baseline."""
    with store._connect(with_vector=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT ls.member_id, ls.paper_id, ls.created_at AS saved_at,
                       m.department AS member_dept,
                       p.source, p.pdf_path,
                       COALESCE(pgm.pagerank, 0.0) AS pagerank
                FROM library_saves ls
                INNER JOIN university_members m ON m.id = ls.member_id
                INNER JOIN papers p ON p.id = ls.paper_id
                LEFT JOIN paper_graph_metrics pgm ON pgm.paper_id = p.id
                WHERE p.visibility = 'public'
                ORDER BY ls.member_id ASC, ls.created_at ASC, ls.paper_id ASC
                """
            )
            rows = list(cur.fetchall())

    by_member: dict[int, list[dict[str, Any]]] = defaultdict(list)
    paper_dept: dict[int, str] = {}
    paper_pr: dict[int, float] = {}
    for r in rows:
        pid = int(r["paper_id"])
        by_member[int(r["member_id"])].append(dict(r))
        path = str(r.get("pdf_path") or "")
        if "data/library/" in path:
            parts = path.split("data/library/", 1)[1].split("/")
            if parts and parts[0]:
                paper_dept[pid] = parts[0].upper()
        paper_pr[pid] = float(r.get("pagerank") or 0.0)

    train_tx: dict[int, set[int]] = defaultdict(set)
    test_holdout: dict[int, set[int]] = {}
    member_dept_map: dict[int, str] = {}
    train_pop: dict[int, int] = defaultdict(int)

    for mid, items in by_member.items():
        member_dept_map[mid] = str(items[0].get("member_dept") or "")
        if len(items) >= 5:
            split = max(1, int(len(items) * 0.8))
            train_items = items[:split]
            test_items = items[split:]
            for it in train_items:
                pid = int(it["paper_id"])
                train_tx[mid].add(pid)
                train_pop[pid] += 1
            test_holdout[mid] = {int(it["paper_id"]) for it in test_items}
        else:
            for it in items:
                pid = int(it["paper_id"])
                train_tx[mid].add(pid)
                train_pop[pid] += 1

    if not test_holdout:
        return {"status": "insufficient_holdout_users"}

    # Build FP-Growth + Item-CF association scores strictly from `train_tx` (zero test leakage)
    train_baskets = [list(pids) for pids in train_tx.values() if len(pids) >= 2]
    assoc_list = compute_cosave_associations(train_baskets, min_support=0.015)
    neighbors: dict[int, list[tuple[int, float]]] = defaultdict(list)
    for a in assoc_list:
        neighbors[int(a["source_paper_id"])].append((int(a["target_paper_id"]), float(a["jaccard_cf"]) * float(a["lift"])))

    all_papers = sorted(train_pop.keys(), key=lambda p: -train_pop[p])
    pop_p = pop_r = pop_ndcg = 0.0
    cf_p = cf_r = cf_ndcg = 0.0

    for mid, gold in test_holdout.items():
        seen = train_tx[mid]
        m_dept = member_dept_map.get(mid, "")

        # Baseline: global popularity excluding already-saved
        pop_ranked = [p for p in all_papers if p not in seen]
        p1, r1 = _precision_recall_at_k(pop_ranked, gold, k=k)
        pop_p += p1
        pop_r += r1
        pop_ndcg += _ndcg_at_k(pop_ranked, gold, k=k)

        # Hybrid Personalized + Item-CF + FP-Growth Lift + Dept Affinity + PageRank
        cf_scores: dict[int, float] = defaultdict(float)
        for spid in seen:
            for tpid, weight in neighbors.get(spid, []):
                if tpid not in seen:
                    cf_scores[tpid] += weight

        max_cf = max(cf_scores.values(), default=1.0) or 1.0
        max_pop_val = max(train_pop.values(), default=1) or 1
        max_pr = max(paper_pr.values(), default=1.0) or 1.0
        scored_cands: list[tuple[float, int]] = []
        for p in all_papers:
            if p in seen:
                continue
            cf_norm = cf_scores.get(p, 0.0) / max_cf
            pop_norm = math.log1p(train_pop[p]) / math.log1p(max_pop_val)
            dept_bonus = 0.25 if paper_dept.get(p) == m_dept else 0.0
            pr_norm = paper_pr.get(p, 0.0) / max_pr
            total = 0.50 * cf_norm + 0.25 * dept_bonus + 0.15 * pop_norm + 0.10 * pr_norm
            scored_cands.append((total, p))
        scored_cands.sort(reverse=True)
        cf_ranked = [pid for _, pid in scored_cands]

        p2, r2 = _precision_recall_at_k(cf_ranked, gold, k=k)
        cf_p += p2
        cf_r += r2
        cf_ndcg += _ndcg_at_k(cf_ranked, gold, k=k)

    n_u = len(test_holdout)
    return {
        "active_users_evaluated": n_u,
        "baseline_popularity": {
            f"precision_at_{k}": round(pop_p / n_u, 4),
            f"recall_at_{k}": round(pop_r / n_u, 4),
            f"ndcg_at_{k}": round(pop_ndcg / n_u, 4),
        },
        "personalized_cosave_cf": {
            f"precision_at_{k}": round(cf_p / n_u, 4),
            f"recall_at_{k}": round(cf_r / n_u, 4),
            f"ndcg_at_{k}": round(cf_ndcg / n_u, 4),
        },
    }


def evaluate_trends_and_spam(store: Any, ground_truth: dict[str, Any]) -> dict[str, Any]:
    """Evaluate Sliding-Window Topic Spike Detection & Explainable Spam Monitoring vs planted ground truth."""
    with store._connect(with_vector=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT m.department, ae.event_type, ae.topic, ae.created_at
                FROM activity_events ae
                INNER JOIN university_members m ON m.id = ae.member_id
                WHERE ae.topic IS NOT NULL
                """
            )
            events = [dict(r) for r in cur.fetchall()]
            cur.execute("SELECT id, name, email, role, department, joined_at FROM university_members")
            members = [dict(r) for r in cur.fetchall()]
            cur.execute("SELECT id, author_id, title, body, upvotes, created_at FROM university_posts")
            posts = [dict(r) for r in cur.fetchall()]
            cur.execute("SELECT follower_id, followee_id, created_at FROM member_follows")
            follows = [dict(r) for r in cur.fetchall()]
            cur.execute("SELECT post_id, reason, created_at FROM post_reports")
            reports = [dict(r) for r in cur.fetchall()]

    # Trend spike evaluation
    gt_spikes = {str(s["topic"]).strip().lower() for s in (ground_truth.get("topic_spikes") or [])}
    trend_out = detect_topic_spikes_from_events(events, window_days=7)
    pred_spikes = {str(ep["topic"]).strip().lower() for ep in (trend_out.get("spike_episodes") or [])}
    all_topics = {str(e.get("topic") or "").strip().lower() for e in events if str(e.get("topic") or "").strip()}

    t_tp = len(pred_spikes & gt_spikes)
    t_fp = len(pred_spikes - gt_spikes)
    t_fn = len(gt_spikes - pred_spikes)
    t_neg = max(1, len(all_topics - gt_spikes))

    # Spam detection evaluation
    gt_spam = {int(s["member_id"]) for s in (ground_truth.get("spam_accounts") or []) if s.get("member_id")}
    spam_alerts = detect_spam_accounts_and_posts(members, posts, follows, reports)
    pred_spam = {
        int(a["target_id"])
        for a in spam_alerts
        if a["target_type"] == "member" and str(a["target_id"]).isdigit()
    }
    s_tp = len(pred_spam & gt_spam)
    s_fp = len(pred_spam - gt_spam)
    s_fn = len(gt_spam - pred_spam)
    s_prec = s_tp / max(1, s_tp + s_fp)
    s_rec = s_tp / max(1, s_tp + s_fn)
    s_f1 = (2 * s_prec * s_rec / (s_prec + s_rec)) if (s_prec + s_rec) > 0 else 0.0

    return {
        "trend_spike_detection": {
            "planted_spikes": sorted(gt_spikes),
            "detected_spikes": sorted(pred_spikes),
            "precision": round(t_tp / max(1, t_tp + t_fp), 4),
            "recall": round(t_tp / max(1, t_tp + t_fn), 4),
            "false_positive_rate": round(t_fp / t_neg, 4),
        },
        "spam_detection": {
            "planted_spam_accounts": len(gt_spam),
            "detected_spam_accounts": len(pred_spam),
            "precision": round(s_prec, 4),
            "recall": round(s_rec, 4),
            "f1": round(s_f1, 4),
            "tp": s_tp,
            "fp": s_fp,
            "fn": s_fn,
        },
    }


def evaluate_pdf_assistant(store: Any, qa_pipe: Any) -> dict[str, Any]:
    """Evaluate F8 Intent Routing, Page/Passage Retrieval Recall@K, and Citation Grounding Integrity."""
    intent_cases = [
        ("Hi.", "greeting", True),
        ("Hello!", "greeting", True),
        ("What can you do?", "greeting", True),
        ("Explain RAG.", "general_explanation", False),
        ("What is diffusion?", "general_question", False),
        ("What is this paper about?", "pdf_summary", True),
        ("Explain this PDF.", "pdf_summary", True),
        ("Explain the methodology.", "section_question", True),
        ("What dataset did they use?", "section_question", True),
        ("Explain page 5.", "page_question", True),
        ("What are its limitations?", "section_question", True),
        ("Explain this particular paragraph.", "excerpt_explanation", True),
    ]
    correct_intents = 0
    for q, expected_intent, has_doc in intent_cases:
        dec = detect_intent(q, paper_id=(1 if has_doc else None))
        if dec.intent == expected_intent:
            correct_intents += 1

    # Retrieval Recall@5 across sampled real papers with >=3 pages
    with store._connect(with_vector=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, title
                FROM papers
                WHERE visibility = 'public' AND COALESCE(page_count, 0) >= 3
                ORDER BY id ASC
                LIMIT 10
                """
            )
            sample_papers = list(cur.fetchall())

    recalls: list[float] = []
    if qa_pipe and sample_papers:
        for sp in sample_papers:
            pid = int(sp["id"])
            title_q = str(sp["title"])
            hits = qa_pipe.retrieve(title_q, top_k=5, authorized_user_id=None)
            hit_pids = [int(h.paper_id) for h in hits]
            recalls.append(1.0 if pid in hit_pids else 0.0)

    # Citation verification audit against grounded & ungrounded labels
    valid_labels = {"S1"}
    clean_ok, cited_ok = verify_and_clean_citations("Dense retrieval uses DPR [S1].", valid_labels)
    clean_bad, cited_bad = verify_and_clean_citations("Invented claim [S99] and real claim [S1].", valid_labels)
    citation_integrity_ok = (cited_ok == ["S1"]) and (cited_bad == ["S1"]) and ("[S99]" not in clean_bad)

    return {
        "intent_classification_accuracy": round(correct_intents / len(intent_cases), 4),
        "intent_cases_passed": f"{correct_intents}/{len(intent_cases)}",
        "retrieval_recall_at_5": round(sum(recalls) / max(1, len(recalls)), 4) if recalls else None,
        "retrieval_papers_tested": len(recalls),
        "citation_integrity_verified": citation_integrity_ok,
        "note": "Live LLM answer correctness depends on LM Studio / Gemini reachability; retrieval, intent, and citation verification are deterministic.",
    }


def run_all_evaluations(
    settings: Settings | None = None,
    *,
    store: Any = None,
    embedder: Any = None,
    qa_pipe: Any = None,
) -> dict[str, Any]:
    """Run every mandatory DMW quantitative benchmark and persist `evaluation_results.json`."""
    from research_pipeline.pipeline import ResearchIngestionPipeline
    from research_pipeline.rag import ResearchQAPipeline

    cfg = settings or Settings()
    if store is None or embedder is None:
        pipe = ResearchIngestionPipeline(cfg)
        store = pipe.store
        embedder = pipe.embedder
    if qa_pipe is None:
        qa_pipe = ResearchQAPipeline(cfg, embedder=embedder, store=store)

    gt_path = cfg.data_dir / "commons" / "ground_truth.json"
    ground_truth: dict[str, Any] = {}
    if gt_path.is_file():
        ground_truth = json.loads(gt_path.read_text(encoding="utf-8"))

    results = {
        "evaluated_at": datetime.now(timezone.utc).isoformat(),
        "dataset": ground_truth.get("counts") or {},
        "search": evaluate_unified_search(store, embedder, k=5),
        "deduplication": evaluate_deduplication(store, ground_truth),
        "author_and_researcher_matching": evaluate_author_resolution_and_matching(store, ground_truth, k=5),
        "recommendations": evaluate_recommendations(store, k=5),
        "trends_and_spam": evaluate_trends_and_spam(store, ground_truth),
        "pdf_assistant": evaluate_pdf_assistant(store, qa_pipe),
        "limitations": [
            "Recommendation holdout splits synthetic campus timestamps when organic user saves are below threshold.",
            "External OpenAlex/arXiv live queries depend on external network availability during refresh; search benchmark runs deterministically against local PostgreSQL + pgvector indexed records.",
            "End-to-end generative fluency requires LM Studio or GEMINI_API_KEY configured; deterministic RAG evaluation isolates intent routing, vector/lexical retrieval Recall@5, and regex citation enforcement.",
        ],
    }
    out_file = cfg.data_dir / "commons" / "evaluation_results.json"
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    return results
