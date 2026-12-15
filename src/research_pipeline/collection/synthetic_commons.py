"""Deterministic synthetic university commons & planted ground-truth generator (Page 5)."""

from __future__ import annotations

import hashlib
import random
from datetime import datetime, timedelta, timezone
from typing import Any

from research_pipeline.collection.departments import CHANAKYA_DEPARTMENTS, DEPT_BY_CODE

_FIRST_NAMES = (
    "Aarav", "Aditi", "Akash", "Ananya", "Arjun", "Bhavna", "Chirag", "Deepika",
    "Dev", "Divya", "Eshan", "Gaurav", "Harsh", "Isha", "Karthik", "Kavya",
    "Lakshmi", "Manish", "Meera", "Nikhil", "Nisha", "Pranav", "Priya", "Rahul",
    "Rhea", "Rohan", "Saanvi", "Siddharth", "Sneha", "Tanvi", "Varun", "Vikram",
)
_LAST_NAMES = (
    "Agarwal", "Bhat", "Chatterjee", "Deshmukh", "Gowda", "Hegde", "Iyer", "Joshi",
    "Kulkarni", "Menon", "Murthy", "Nair", "Patel", "Prasad", "Rao", "Reddy",
    "Sastry", "Sen", "Sharma", "Shetty", "Singh", "Subramanian", "Tiwari", "Verma",
)
_COLLECTIONS = ("Core Reading", "DMW Literature", "Methods & Baselines", "Lab Seminars", "Exam Prep")
_POST_TEMPLATES = (
    "Notes on '{title}': practical takeaways for {topic}",
    "Comparing methods from '{title}' with our {dept} baseline",
    "Has anyone reproduced the evaluation metrics in '{title}'?",
    "Reading group summary — '{title}' ({topic})",
    "Dataset & implementation discussion around {topic} ('{title}')",
)
_COMMENT_TEMPLATES = (
    "Good catch — section on {topic} aligns well with our lab experiments.",
    "We tested this approach on the {dept} benchmark and saw similar trends.",
    "Saving this to our shared collection; the methodology reference helps.",
    "Do you have the citation graph links for follow-up work on {topic}?",
    "Great breakdown! Worth comparing against baseline TF-IDF + vector hybrid search.",
)
_SPAM_TEXTS = (
    "URGENT PROMO!!! Buy instant citation boosts and guaranteed acceptance today http://spam-promo.example/deal",
    "FREE CRYPTO & EXAM LEAKS CLICK NOW http://spam-mirror.example/win",
    "Get 1000 followers fast!! Best cheap assignment writing service http://spam-promo.example/essay",
)


def _format_author_variants(full_name: str) -> list[str]:
    parts = [p.strip() for p in full_name.split() if p.strip()]
    if len(parts) < 2:
        return [full_name]
    first, last = parts[0], parts[-1]
    middle = " ".join(parts[1:-1])
    variants = [full_name]
    if middle:
        variants.append(f"{first[0]}. {middle[0]}. {last}")
        variants.append(f"{first} {middle[0]}. {last}")
    variants.append(f"{first[0]}. {last}")
    variants.append(f"{last}, {first}")
    variants.append(f"{last}, {first[0]}.")
    deduped: list[str] = []
    for v in variants:
        if v not in deduped:
            deduped.append(v)
    return deduped


def generate_synthetic_commons(
    papers: list[dict[str, Any]],
    rss_articles: list[dict[str, Any]],
    *,
    seed: int = 42,
    reference_now: datetime | None = None,
) -> dict[str, Any]:
    """Generate >=50 members, >=2k posts/comments, >=10k events (6+ months) & planted truth."""
    rng = random.Random(seed)
    end_dt = reference_now or datetime(2026, 11, 26, 12, 0, 0, tzinfo=timezone.utc)
    span_days = 210  # 7 months (>= 6 months)
    start_dt = end_dt - timedelta(days=span_days)

    # Index papers by department for realistic department-biased activity
    papers_by_dept: dict[str, list[dict[str, Any]]] = {d.code: [] for d in CHANAKYA_DEPARTMENTS}
    for idx, p in enumerate(papers, start=1):
        p_copy = dict(p)
        p_copy.setdefault("paper_uid", p_copy.get("openalex_id") or p_copy.get("arxiv_id") or p_copy.get("sha256", "")[:16])
        p_copy["seq_id"] = idx
        dept = str(p_copy.get("department") or "CSE")
        if dept not in papers_by_dept:
            dept = CHANAKYA_DEPARTMENTS[idx % len(CHANAKYA_DEPARTMENTS)].code
        papers_by_dept[dept].append(p_copy)

    # 1. Members: 88 regular members across 8 departments + 4 spam accounts = 92 members
    members: list[dict[str, Any]] = []
    dept_member_ids: dict[str, list[int]] = {d.code: [] for d in CHANAKYA_DEPARTMENTS}
    role_pool = (["student"] * 6) + (["researcher"] * 2) + (["faculty"] * 2)

    member_id = 1
    used_names: set[str] = set()
    for dept in CHANAKYA_DEPARTMENTS:
        for slot in range(11):
            while True:
                full_name = f"{rng.choice(_FIRST_NAMES)} {rng.choice(_LAST_NAMES)}"
                if full_name not in used_names:
                    used_names.add(full_name)
                    break
            role = "admin" if (slot == 0 and member_id in (1, 12, 23, 34)) else rng.choice(role_pool)
            interests = rng.sample(list(dept.topics), k=min(3, len(dept.topics)))
            # Add occasional interdisciplinary interest
            other_dept = rng.choice([d for d in CHANAKYA_DEPARTMENTS if d.code != dept.code])
            interests.append(rng.choice(other_dept.topics))
            handle = full_name.lower().replace(" ", ".")
            joined_at = start_dt - timedelta(days=rng.randint(1, 180))
            members.append(
                {
                    "id": member_id,
                    "member_key": f"cu_{dept.code.lower()}_{member_id:03d}",
                    "name": full_name,
                    "email": f"{handle}{member_id}@chanakya.edu.in",
                    "role": role,
                    "department": dept.code,
                    "interests": interests,
                    "bio": f"{role.title()} in {dept.name} researching {', '.join(interests[:2])}.",
                    "joined_at": joined_at.isoformat(),
                }
            )
            dept_member_ids[dept.code].append(member_id)
            member_id += 1

    # 4 planted spam accounts (no special schema column: detected only by behavior & ground_truth.json)
    planted_spam_accounts: list[dict[str, Any]] = []
    spam_specs = [
        ("Kiran Deals", "CSE", "high_frequency_link_spam"),
        ("FastPub Bot", "DMW", "duplicate_promo_flood"),
        ("CiteBoost Helper", "ECO", "excessive_follow_and_url_spam"),
        ("ExamVault Mirror", "ECE", "burst_phishing_posts"),
    ]
    for idx, (sname, sdept, pattern) in enumerate(spam_specs, start=1):
        sid = member_id
        joined_at = end_dt - timedelta(days=rng.randint(4, 25))
        s_key = f"cu_{sdept.lower()}_{sid:03d}"
        members.append(
            {
                "id": sid,
                "member_key": s_key,
                "name": sname,
                "email": f"promo.acct{idx}@chanakya.edu.in",
                "role": "student",
                "department": sdept,
                "interests": list(DEPT_BY_CODE[sdept].topics[:2]),
                "bio": "Research sharing hub",
                "joined_at": joined_at.isoformat(),
            }
        )
        dept_member_ids[sdept].append(sid)
        planted_spam_accounts.append(
            {"member_id": sid, "member_key": s_key, "name": sname, "department": sdept, "pattern": pattern, "post_ids": []}
        )
        member_id += 1

    spam_id_set = {s["member_id"] for s in planted_spam_accounts}
    regular_members = [m for m in members if m["id"] not in spam_id_set]

    # 2. Follow links between members
    follows: list[dict[str, Any]] = []
    follow_pairs: set[tuple[int, int]] = set()
    for m in regular_members:
        same_dept = [mid for mid in dept_member_ids[m["department"]] if mid != m["id"] and mid not in spam_id_set]
        other_ids = [x["id"] for x in regular_members if x["department"] != m["department"]]
        picks = rng.sample(same_dept, k=min(len(same_dept), rng.randint(4, 7)))
        picks += rng.sample(other_ids, k=min(len(other_ids), rng.randint(2, 4)))
        for target_id in picks:
            if (m["id"], target_id) not in follow_pairs:
                follow_pairs.add((m["id"], target_id))
                follows.append(
                    {
                        "follower_id": m["id"],
                        "followee_id": target_id,
                        "created_at": (start_dt + timedelta(days=rng.randint(0, 60))).isoformat(),
                    }
                )
    # Spam accounts follow almost everyone to attract follow-backs
    for s in planted_spam_accounts:
        for target in rng.sample(regular_members, k=min(45, len(regular_members))):
            if (s["member_id"], target["id"]) not in follow_pairs:
                follow_pairs.add((s["member_id"], target["id"]))
                follows.append(
                    {
                        "follower_id": s["member_id"],
                        "followee_id": target["id"],
                        "created_at": (end_dt - timedelta(days=rng.randint(1, 10))).isoformat(),
                    }
                )

    def _random_ts() -> datetime:
        # Realistic weekly wave (busier Tue-Fri) across 210 days
        while True:
            day_offset = rng.randint(0, span_days - 1)
            dt = start_dt + timedelta(days=day_offset, hours=rng.randint(8, 22), minutes=rng.randint(0, 59))
            if dt.weekday() >= 5 and rng.random() < 0.45:
                continue
            return dt

    # 3. Library saves (~2,800) with co-save affinity for collaborative filtering & FP-Growth
    saves: list[dict[str, Any]] = []
    save_seen: set[tuple[int, str]] = set()
    save_id = 1
    for m in regular_members:
        dept = DEPT_BY_CODE[m["department"]]
        dept_pool = papers_by_dept.get(dept.code) or papers
        all_pool = papers
        # Core favorites inside department + cross-dept exploratory saves
        n_saves = rng.randint(26, 40)
        chosen: list[dict[str, Any]] = []
        if dept_pool:
            chosen.extend(rng.sample(dept_pool, k=min(len(dept_pool), int(n_saves * 0.78))))
        remaining = n_saves - len(chosen)
        if remaining > 0 and all_pool:
            chosen.extend(rng.sample(all_pool, k=min(len(all_pool), remaining)))
        for paper in chosen:
            sha = str(paper["sha256"])
            if (m["id"], sha) in save_seen:
                continue
            save_seen.add((m["id"], sha))
            ts = _random_ts()
            saves.append(
                {
                    "id": save_id,
                    "member_id": m["id"],
                    "paper_sha256": sha,
                    "paper_title": paper["title"],
                    "department": m["department"],
                    "collection_name": rng.choice(dept.collections),
                    "private_note": f"Relevant to {rng.choice(m['interests'])}; check benchmarks.",
                    "created_at": ts.isoformat(),
                }
            )
            save_id += 1

    # 4. Posts (~920) & Comments (~2,150) >= 2,000 over 210 days
    posts: list[dict[str, Any]] = []
    comments: list[dict[str, Any]] = []
    post_id = 1
    comment_id = 1

    # Regular member posts (~860)
    for _ in range(860):
        m = rng.choice(regular_members)
        dept = DEPT_BY_CODE[m["department"]]
        pool = papers_by_dept.get(dept.code) or papers
        paper = rng.choice(pool) if pool else None
        topic = rng.choice(m["interests"])
        ts = _random_ts()
        title_str = _POST_TEMPLATES[rng.randrange(len(_POST_TEMPLATES))].format(
            title=(paper["title"][:68] if paper else topic),
            topic=topic,
            dept=dept.code,
        )
        rss_ref = rng.choice(rss_articles)["url"] if rss_articles and rng.random() < 0.25 else None
        body = (
            f"Exploring {topic} in {dept.name}. "
            + (f"Linked library paper: {paper['title']} ({paper.get('published_year') or 'n/a'}). " if paper else "")
            + (f"Related article: {rss_ref}" if rss_ref else "Open for reading group feedback and replication notes.")
        )
        posts.append(
            {
                "id": post_id,
                "author_id": m["id"],
                "department": m["department"],
                "title": title_str,
                "body": body,
                "tags": list({topic, dept.code.lower(), rng.choice(dept.topics)}),
                "paper_sha256": paper["sha256"] if paper else None,
                "upvotes": rng.randint(0, 42),
                "created_at": ts.isoformat(),
            }
        )
        # Attach 2-3 comments per post
        n_comments = rng.randint(2, 3)
        prev_cid: int | None = None
        for c_idx in range(n_comments):
            cm = rng.choice(regular_members if rng.random() < 0.35 else [x for x in regular_members if x["department"] == m["department"]] or regular_members)
            cts = ts + timedelta(hours=rng.randint(1, 72))
            if cts > end_dt:
                cts = end_dt - timedelta(minutes=rng.randint(5, 180))
            comments.append(
                {
                    "id": comment_id,
                    "post_id": post_id,
                    "author_id": cm["id"],
                    "parent_comment_id": prev_cid if c_idx > 0 and rng.random() < 0.4 else None,
                    "body": rng.choice(_COMMENT_TEMPLATES).format(topic=topic, dept=dept.code),
                    "upvotes": rng.randint(0, 14),
                    "created_at": cts.isoformat(),
                }
            )
            prev_cid = comment_id
            comment_id += 1
        post_id += 1

    # Planted spam bursts (~64 repetitive posts from the 4 spam accounts)
    for spam_info in planted_spam_accounts:
        burst_base = end_dt - timedelta(days=rng.randint(2, 12), hours=rng.randint(1, 10))
        for b in range(16):
            pts = burst_base + timedelta(minutes=b * rng.randint(2, 6))
            spam_msg = _SPAM_TEXTS[b % len(_SPAM_TEXTS)]
            posts.append(
                {
                    "id": post_id,
                    "author_id": spam_info["member_id"],
                    "department": spam_info["department"],
                    "title": spam_msg[:75],
                    "body": spam_msg,
                    "tags": ["promo", "urgent", spam_info["department"].lower()],
                    "paper_sha256": None,
                    "upvotes": 0,
                    "created_at": pts.isoformat(),
                }
            )
            spam_info["post_ids"].append(post_id)
            post_id += 1

    # 5. Activity events (~14,500 save/view/search events >= 10,000 over 210 days) + 4 planted topic spikes
    events: list[dict[str, Any]] = []
    event_id = 1
    for s in saves:
        events.append(
            {
                "id": event_id,
                "member_id": s["member_id"],
                "event_type": "save",
                "paper_sha256": s["paper_sha256"],
                "query_text": None,
                "topic": s["department"],
                "created_at": s["created_at"],
            }
        )
        event_id += 1

    for _ in range(10600):
        m = rng.choice(regular_members)
        dept = DEPT_BY_CODE[m["department"]]
        pool = papers_by_dept.get(dept.code) or papers
        ev_type = "view" if rng.random() < 0.65 else "search"
        topic = rng.choice(dept.topics)
        paper = rng.choice(pool) if pool and (ev_type == "view" or rng.random() < 0.5) else None
        events.append(
            {
                "id": event_id,
                "member_id": m["id"],
                "event_type": ev_type,
                "paper_sha256": paper["sha256"] if (paper and ev_type == "view") else None,
                "query_text": topic if ev_type == "search" else None,
                "topic": topic,
                "created_at": _random_ts().isoformat(),
            }
        )
        event_id += 1

    # Inject 4 multi-day topic spikes
    spike_specs = [
        ("retrieval-augmented generation", "CSE", 14, 10, 320),
        ("minhash deduplication", "DMW", 35, 31, 290),
        ("differential privacy", "CYB", 62, 58, 280),
        ("autonomous drone slam", "ROB", 88, 84, 270),
    ]
    planted_spikes: list[dict[str, Any]] = []
    for topic, dept_code, days_ago_start, days_ago_end, spike_count in spike_specs:
        win_start = end_dt - timedelta(days=days_ago_start)
        win_end = end_dt - timedelta(days=days_ago_end)
        baseline_daily = round(sum(1 for e in events if e["topic"] == topic) / span_days, 2)
        pool = papers_by_dept.get(dept_code) or papers
        for _ in range(spike_count):
            m = rng.choice(regular_members)
            ev_ts = win_start + timedelta(seconds=rng.randint(0, int((win_end - win_start).total_seconds())))
            ev_type = rng.choice(("search", "search", "view"))
            paper = rng.choice(pool) if pool and ev_type == "view" else None
            events.append(
                {
                    "id": event_id,
                    "member_id": m["id"],
                    "event_type": ev_type,
                    "paper_sha256": paper["sha256"] if paper else None,
                    "query_text": topic if ev_type == "search" else None,
                    "topic": topic,
                    "created_at": ev_ts.isoformat(),
                }
            )
            event_id += 1
        # Also inject 18 spike posts during the spike window
        for _ in range(18):
            m = rng.choice(regular_members)
            pts = win_start + timedelta(seconds=rng.randint(0, int((win_end - win_start).total_seconds())))
            posts.append(
                {
                    "id": post_id,
                    "author_id": m["id"],
                    "department": dept_code,
                    "title": f"Trending discussion on {topic} benchmarks",
                    "body": f"Surge in new preprints and implementations covering {topic}.",
                    "tags": [topic, dept_code.lower(), "trending"],
                    "paper_sha256": rng.choice(pool)["sha256"] if pool else None,
                    "upvotes": rng.randint(5, 65),
                    "created_at": pts.isoformat(),
                }
            )
            post_id += 1

        days_len = max(1, days_ago_start - days_ago_end)
        planted_spikes.append(
            {
                "topic": topic,
                "department": dept_code,
                "window_start": win_start.isoformat(),
                "window_end": win_end.isoformat(),
                "injected_spike_events": spike_count + 18,
                "baseline_daily_rate": baseline_daily,
                "spike_daily_rate": round((spike_count + 18) / days_len, 2),
            }
        )

    # 6. Planted duplicate papers (external catalog snapshot with 30 deliberate duplicates)
    external_catalog: list[dict[str, Any]] = []
    planted_duplicates: list[dict[str, Any]] = []
    for idx, p in enumerate(papers):
        rec_id = f"ext_canon_{idx + 1:04d}"
        external_catalog.append(
            {
                "record_id": rec_id,
                "source": p.get("original_source") or "openalex",
                "canonical_uid": p.get("openalex_id") or p.get("arxiv_id") or p["sha256"][:16],
                "title": p["title"],
                "authors": p.get("authors") or [],
                "abstract": p.get("abstract") or "",
                "doi": p.get("doi"),
                "arxiv_id": p.get("arxiv_id"),
                "openalex_id": p.get("openalex_id"),
                "department": p.get("department"),
                "published_year": p.get("published_year"),
            }
        )

    dup_candidates = [p for p in papers if len(p.get("title") or "") > 25][:30]
    for idx, p in enumerate(dup_candidates, start=1):
        orig_title = str(p["title"])
        mode = idx % 3
        if mode == 0:
            mutated_title = f"{orig_title.rstrip('.')} [Preprint]"
            reason = "cross_source_arxiv_preprint_suffix"
        elif mode == 1 and ":" in orig_title:
            mutated_title = orig_title.split(":", 1)[0].strip()
            reason = "subtitle_stripped_variant"
        else:
            mutated_title = orig_title.replace("-", " ").lower()
            reason = "punctuation_and_case_variant"

        dup_id = f"ext_dup_{idx:03d}"
        canon_uid = p.get("openalex_id") or p.get("arxiv_id") or p["sha256"][:16]
        external_catalog.append(
            {
                "record_id": dup_id,
                "source": "arxiv" if p.get("original_source") == "openalex" else "semantic_scholar",
                "canonical_uid": None,
                "title": mutated_title,
                "authors": [a for a in (p.get("authors") or [])[:4]],
                "abstract": (p.get("abstract") or "")[:600],
                "doi": None if idx % 2 == 0 else p.get("doi"),
                "arxiv_id": p.get("arxiv_id"),
                "openalex_id": None,
                "department": p.get("department"),
                "published_year": p.get("published_year"),
            }
        )
        planted_duplicates.append(
            {
                "canonical_record_id": f"ext_canon_{papers.index(p) + 1:04d}",
                "duplicate_record_id": dup_id,
                "paper_sha256": p["sha256"],
                "canonical_uid": canon_uid,
                "title_canonical": orig_title,
                "title_duplicate": mutated_title,
                "mutation_type": reason,
            }
        )

    # 7. Author mentions & planted author name variants (~35 real author clusters)
    author_mentions: list[dict[str, Any]] = []
    planted_author_variants: list[dict[str, Any]] = []
    seen_canonical_authors: set[str] = set()
    mention_id = 1
    for p in papers:
        for author in p.get("authors") or []:
            if " " not in author.strip():
                continue
            variants = _format_author_variants(author.strip())
            if len(variants) >= 3 and author not in seen_canonical_authors and len(planted_author_variants) < 35:
                seen_canonical_authors.add(author)
                group_key = hashlib.sha1(author.encode("utf-8")).hexdigest()[:10]
                for v_idx, variant_name in enumerate(variants[:4]):
                    author_mentions.append(
                        {
                            "id": mention_id,
                            "paper_sha256": p["sha256"],
                            "observed_name": variant_name,
                            "source": ("openalex", "arxiv", "semantic_scholar", "university_library")[v_idx % 4],
                            "variant_group": group_key,
                        }
                    )
                    mention_id += 1
                planted_author_variants.append(
                    {
                        "canonical_author": author,
                        "variant_group": group_key,
                        "variants": variants[:4],
                        "paper_sha256": p["sha256"],
                    }
                )
                break
        if len(planted_author_variants) >= 35:
            break

    ground_truth = {
        "seed": seed,
        "generated_at": end_dt.isoformat(),
        "span_days": span_days,
        "counts": {
            "seed_papers": len(papers),
            "departments": len(CHANAKYA_DEPARTMENTS),
            "members": len(members),
            "regular_members": len(regular_members),
            "spam_accounts": len(planted_spam_accounts),
            "follows": len(follows),
            "library_saves": len(saves),
            "posts": len(posts),
            "comments": len(comments),
            "posts_and_comments_total": len(posts) + len(comments),
            "activity_events": len(events),
            "rss_articles": len(rss_articles),
            "planted_duplicate_pairs": len(planted_duplicates),
            "planted_author_variant_groups": len(planted_author_variants),
            "planted_topic_spikes": len(planted_spikes),
        },
        "duplicate_papers": planted_duplicates,
        "author_name_variants": planted_author_variants,
        "spam_accounts": planted_spam_accounts,
        "topic_spikes": planted_spikes,
    }

    return {
        "university_members": members,
        "member_follows": follows,
        "library_saves": saves,
        "university_posts": posts,
        "university_comments": comments,
        "activity_events": events,
        "external_catalog_with_duplicates": external_catalog,
        "author_mentions": author_mentions,
        "ground_truth": ground_truth,
    }
