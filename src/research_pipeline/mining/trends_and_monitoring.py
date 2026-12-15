"""F7 Research Trend Mining, Sliding-Window Z-Score Spike Detection & Explainable Spam Monitoring."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import re
from typing import Any

from psycopg.types.json import Jsonb

_SPAM_URL_RE = re.compile(r"https?://[^\s]+", re.IGNORECASE)
_SPAM_PHRASES = (
    "urgent promo", "free crypto", "exam leaks", "buy instant citation",
    "guaranteed acceptance", "get 1000 followers", "cheap assignment",
)


def _normalize_topic(raw: str | None) -> str:
    if not raw:
        return ""
    return " ".join(str(raw).strip().lower().split())


def detect_topic_spikes_from_events(
    events: list[dict[str, Any]],
    *,
    window_days: int = 7,
    department: str | None = None,
    z_threshold: float = 6.0,
    min_growth_ratio: float = 4.0,
    min_window_count: int = 25,
) -> dict[str, Any]:
    """Run sliding-window z-score spike detection separating sudden surges from steady popular topics."""
    filtered = [
        e
        for e in events
        if (not department or str(e.get("department") or "").upper() == department.upper())
        and (_normalize_topic(e.get("topic")))
    ]
    if not filtered:
        return {
            "window_days": window_days,
            "method": "Sliding-Window Z-Score & Growth Ratio",
            "trending_topics": [],
            "top_topics": [],
            "department_trends": [],
            "spike_episodes": [],
            "reference_end": None,
        }

    parsed_events: list[tuple[datetime, str, str]] = []
    for e in filtered:
        ts = e["created_at"]
        if isinstance(ts, str):
            ts = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        parsed_events.append((ts, _normalize_topic(e.get("topic")), str(e.get("department") or "ALL").upper()))

    min_ts = min(t for t, _, _ in parsed_events)
    max_ts = max(t for t, _, _ in parsed_events)

    # 1. Recent active window vs immediate prior equal window relative to latest event horizon
    win_span = max(1, window_days)
    recent_start = max_ts - timedelta(days=win_span)
    prior_start = recent_start - timedelta(days=win_span)
    topic_recent: dict[str, int] = defaultdict(int)
    topic_prior: dict[str, int] = defaultdict(int)
    topic_total: dict[str, int] = defaultdict(int)
    topic_depts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    dept_counts: dict[str, int] = defaultdict(int)
    dept_topics: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))

    for ts, topic, dept in parsed_events:
        topic_total[topic] += 1
        topic_depts[topic][dept] += 1
        dept_counts[dept] += 1
        dept_topics[dept][topic] += 1
        if ts >= recent_start:
            topic_recent[topic] += 1
        elif ts >= prior_start:
            topic_prior[topic] += 1

    # 2. Build daily time series per topic over full observed span to scan sliding sub-windows
    total_days = max(14, (max_ts.date() - min_ts.date()).days + 1)
    daily_series: dict[str, list[int]] = defaultdict(lambda: [0] * total_days)
    for ts, topic, _ in parsed_events:
        day_idx = (ts.date() - min_ts.date()).days
        if 0 <= day_idx < total_days:
            daily_series[topic][day_idx] += 1

    sub_win = min(5, max(3, window_days))
    spike_episodes: list[dict[str, Any]] = []
    latest_stats_by_topic: dict[str, tuple[float, float, float]] = {}
    ever_spiked_topics: set[str] = set()

    for topic, series in daily_series.items():
        if sum(series) < min_window_count:
            continue
        win_totals = [sum(series[i : i + sub_win]) for i in range(0, len(series) - sub_win + 1)]
        if len(win_totals) < 4:
            continue
        # 90% trimmed historical baseline so rare surges do not inflate background dispersion
        sorted_w = sorted(win_totals)
        trimmed = sorted_w[: max(3, int(len(sorted_w) * 0.9))]
        mean_w = sum(trimmed) / len(trimmed)
        var_w = sum((x - mean_w) ** 2 for x in trimmed) / max(1, len(trimmed) - 1)
        std_w = math.sqrt(var_w)
        denom = max(std_w, math.sqrt(max(mean_w, 1.0)), 2.0)

        cur_val = win_totals[-1]
        cur_z = (cur_val - mean_w) / denom
        cur_ratio = cur_val / max(mean_w, 0.5)
        latest_stats_by_topic[topic] = (cur_z, cur_ratio, mean_w)

        # Find strongest contiguous spike episode per topic across the stream
        best_idx = max(range(len(win_totals)), key=lambda idx: win_totals[idx])
        best_val = win_totals[best_idx]
        best_z = (best_val - mean_w) / denom
        best_ratio = best_val / max(mean_w, 0.5)
        if best_val >= min_window_count and best_z >= z_threshold and best_ratio >= min_growth_ratio:
            ep_start = min_ts.date() + timedelta(days=best_idx)
            ep_end = ep_start + timedelta(days=sub_win - 1)
            top_dept = max(topic_depts[topic].items(), key=lambda kv: kv[1])[0]
            ever_spiked_topics.add(topic)
            spike_episodes.append(
                {
                    "topic": topic,
                    "department": department or top_dept,
                    "window_start": ep_start.isoformat(),
                    "window_end": ep_end.isoformat(),
                    "spike_count": int(best_val),
                    "baseline_mean": round(mean_w, 2),
                    "baseline_std": round(std_w, 2),
                    "z_score": round(best_z, 2),
                    "growth_ratio": round(best_ratio, 2),
                    "is_recent": (len(win_totals) - 1 - best_idx) <= max(14, window_days * 2),
                }
            )

    spike_episodes.sort(key=lambda x: (-x["z_score"], -x["spike_count"], x["topic"]))

    trending_topics: list[dict[str, Any]] = []
    for topic, total_cnt in topic_total.items():
        rec_cnt = topic_recent.get(topic, 0)
        prev_cnt = topic_prior.get(topic, 0)
        z_val, ratio_val, base_m = latest_stats_by_topic.get(topic, (0.0, 1.0, total_cnt / max(1.0, total_days / sub_win)))
        top_dept = max(topic_depts[topic].items(), key=lambda kv: kv[1])[0]
        is_current_spike = z_val >= z_threshold and ratio_val >= min_growth_ratio and rec_cnt >= min_window_count
        growth_pct = round(((rec_cnt - prev_cnt) / max(1, prev_cnt)) * 100.0, 1) if (rec_cnt or prev_cnt) else 0.0
        if is_current_spike or topic in ever_spiked_topics:
            classification = "emerging_spike"
        elif growth_pct >= 20.0 or ratio_val >= 1.4:
            classification = "growing"
        else:
            classification = "consistently_popular"
        direction = "up" if (rec_cnt > prev_cnt or is_current_spike) else ("down" if rec_cnt < prev_cnt else "steady")
        trending_topics.append(
            {
                "topic": topic,
                "department": top_dept,
                "department_breakdown": dict(topic_depts[topic]),
                "current_count": int(rec_cnt),
                "previous_count": int(prev_cnt),
                "window_count": int(rec_cnt),
                "total_count": int(total_cnt),
                "baseline_mean": round(base_m, 2),
                "z_score": round(z_val, 2),
                "growth_ratio": round(ratio_val, 2),
                "growth_pct": growth_pct,
                "trend_direction": direction,
                "classification": classification,
                "is_spike": bool(is_current_spike),
                "observation_period": f"{recent_start.date().isoformat()} .. {max_ts.date().isoformat()}",
            }
        )

    trending_topics.sort(key=lambda x: (-x["window_count"], -x["z_score"], -x["total_count"]))
    dept_trends = [
        {
            "department": d,
            "events": cnt,
            "top_topics": sorted(dept_topics[d].items(), key=lambda kv: -kv[1])[:4],
        }
        for d, cnt in sorted(dept_counts.items(), key=lambda kv: -kv[1])
    ]
    top_slice = trending_topics[:25]

    # Chronological bucket series for top 6 topics (daily if window <= 14d, weekly otherwise)
    top_chart_topics = [t["topic"] for t in top_slice[:6]]
    bucket_counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for ts, topic, _ in parsed_events:
        if topic not in top_chart_topics:
            continue
        if window_days <= 14:
            bkey = ts.date().isoformat()
        else:
            bkey = f"{ts.isocalendar().year}-W{ts.isocalendar().week:02d}"
        bucket_counts[bkey][topic] += 1
    time_series_by_topic = [
        {"period": bkey, **{tp: bucket_counts[bkey].get(tp, 0) for tp in top_chart_topics}}
        for bkey in sorted(bucket_counts.keys())[-24:]
    ]

    topic_department_matrix = [
        {
            "topic": t["topic"],
            "departments": t["department_breakdown"],
            "total": t["total_count"],
        }
        for t in top_slice[:12]
    ]

    return {
        "window_days": window_days,
        "method": "Sliding-Window Z-Score & Growth Ratio",
        "reference_end": max_ts.isoformat(),
        "observation_start": min_ts.date().isoformat(),
        "observation_end": max_ts.date().isoformat(),
        "trending_topics": top_slice,
        "top_topics": top_slice,
        "department_trends": dept_trends,
        "spike_episodes": spike_episodes,
        "time_series_by_topic": time_series_by_topic,
        "chart_topics": top_chart_topics,
        "topic_department_matrix": topic_department_matrix,
    }


def detect_spam_accounts_and_posts(
    members: list[dict[str, Any]],
    posts: list[dict[str, Any]],
    follows: list[dict[str, Any]],
    reports: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Explainable behavioral anomaly detection for spam/duplicate/burst/bot accounts.

    Uses strictly observable activity patterns (never inspects synthetic labels/emails).
    """
    posts_by_author: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for p in posts:
        posts_by_author[int(p["author_id"])].append(p)

    following_cnt: dict[int, int] = defaultdict(int)
    follower_cnt: dict[int, int] = defaultdict(int)
    for f in follows:
        following_cnt[int(f["follower_id"])] += 1
        follower_cnt[int(f["followee_id"])] += 1

    reports_by_post: dict[int, int] = defaultdict(int)
    for rep in reports or []:
        reports_by_post[int(rep["post_id"])] += 1

    alerts: list[dict[str, Any]] = []
    for m in members:
        mid = int(m["id"])
        m_posts = posts_by_author.get(mid, [])
        reasons: list[str] = []
        severity_score = 0
        evidence: dict[str, Any] = {
            "post_count": len(m_posts),
            "following_count": following_cnt.get(mid, 0),
            "followers_count": follower_cnt.get(mid, 0),
        }

        # Rule 1: Repeated identical or near-identical post texts
        norm_bodies: dict[str, int] = defaultdict(int)
        url_post_cnt = 0
        promo_phrase_hits = 0
        timestamps: list[datetime] = []
        reported_cnt = 0
        for p in m_posts:
            body_clean = " ".join(str(p.get("body") or "").lower().split())
            norm_bodies[body_clean] += 1
            if _SPAM_URL_RE.search(body_clean):
                url_post_cnt += 1
            if any(phrase in body_clean for phrase in _SPAM_PHRASES):
                promo_phrase_hits += 1
            reported_cnt += reports_by_post.get(int(p["id"]), 0)
            ts = p.get("created_at")
            if isinstance(ts, str):
                ts = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            if isinstance(ts, datetime):
                timestamps.append(ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc))

        max_dup_repeats = max(norm_bodies.values(), default=0)
        evidence["max_duplicate_post_repeats"] = max_dup_repeats
        evidence["url_post_count"] = url_post_cnt
        evidence["promo_phrase_hits"] = promo_phrase_hits

        if max_dup_repeats >= 3:
            reasons.append(f"Repeated identical post content {max_dup_repeats}x")
            severity_score += 3
        if promo_phrase_hits >= 2 or (url_post_cnt >= 5 and len(m_posts) >= 5 and url_post_cnt / len(m_posts) >= 0.7):
            reasons.append(f"Promotional / external link spam pattern ({url_post_cnt} link posts)")
            severity_score += 3

        # Rule 2: Burst posting velocity (>= 5 posts within any 120-minute window)
        timestamps.sort()
        max_burst_2h = 0
        j = 0
        for i, t_end in enumerate(timestamps):
            while j < i and (t_end - timestamps[j]) > timedelta(hours=2):
                j += 1
            max_burst_2h = max(max_burst_2h, i - j + 1)
        evidence["max_posts_in_2h"] = max_burst_2h
        if max_burst_2h >= 5:
            reasons.append(f"High-velocity posting burst ({max_burst_2h} posts within 2 hours)")
            severity_score += 2

        # Rule 3: Abnormal mass-following asymmetry (bot-like follow spam)
        fing = following_cnt.get(mid, 0)
        fwer = follower_cnt.get(mid, 0)
        follow_ratio = fing / max(1, fwer)
        evidence["follow_imbalance_ratio"] = round(follow_ratio, 2)
        if fing >= 25 and follow_ratio >= 3.5:
            reasons.append(f"Excessive one-way following burst ({fing} following vs {fwer} followers)")
            severity_score += 2

        # Rule 4: Zero community upvotes across many burst posts + user reports
        zero_upvote_ratio = (
            sum(1 for p in m_posts if int(p.get("upvotes") or 0) == 0) / max(1, len(m_posts))
            if len(m_posts) >= 6
            else 0.0
        )
        if zero_upvote_ratio >= 0.9 and len(m_posts) >= 8 and (promo_phrase_hits > 0 or max_burst_2h >= 5):
            reasons.append("Zero community engagement across rapid post volume")
            severity_score += 1
        if reported_cnt > 0:
            reasons.append(f"Community flagged ({reported_cnt} report(s))")
            severity_score += 2

        if severity_score >= 3 and reasons:
            severity = "high" if severity_score >= 6 else ("medium" if severity_score >= 4 else "low")
            alerts.append(
                {
                    "alert_key": f"spam_member:{mid}",
                    "alert_type": "spam_account",
                    "severity": severity,
                    "target_type": "member",
                    "target_id": str(mid),
                    "member_id": mid,
                    "member_name": m["name"],
                    "department": m["department"],
                    "title": f"Suspicious activity detected on account '{m['name']}'",
                    "reason": "; ".join(reasons),
                    "evidence": evidence,
                    "flagged_post_ids": [int(p["id"]) for p in m_posts],
                }
            )

    alerts.sort(key=lambda a: (0 if a["severity"] == "high" else (1 if a["severity"] == "medium" else 2), a["member_id"]))
    return alerts


def refresh_trends_and_monitoring(
    store: Any,
    *,
    window_days: int = 7,
    department: str | None = None,
) -> dict[str, Any]:
    """Compute live trend snapshots & explainable spam/spike alerts, persisting to PostgreSQL."""
    with store._connect(with_vector=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT m.department, ae.event_type, ae.topic, ae.created_at
                FROM activity_events ae
                INNER JOIN university_members m ON m.id = ae.member_id
                WHERE ae.topic IS NOT NULL
                UNION ALL
                SELECT COALESCE(m.department, 'CSE') AS department, ua.action_type AS event_type,
                       i.name AS topic, ua.created_at
                FROM user_activity ua
                LEFT JOIN university_members m ON m.user_id = ua.user_id
                INNER JOIN post_interests pi ON ua.target_type = 'post' AND pi.post_id::text = ua.target_id
                INNER JOIN interests i ON i.id = pi.interest_id
                """
            )
            events = [dict(r) for r in cur.fetchall()]

            trends_data = detect_topic_spikes_from_events(events, window_days=window_days, department=department)

            cur.execute("SELECT id, name, email, role, department, joined_at, spam_review_status FROM university_members")
            members = [dict(r) for r in cur.fetchall()]
            cur.execute("SELECT id, author_id, title, body, upvotes, created_at FROM university_posts")
            posts = [dict(r) for r in cur.fetchall()]
            cur.execute("SELECT follower_id, followee_id, created_at FROM member_follows")
            follows = [dict(r) for r in cur.fetchall()]
            cur.execute("SELECT post_id, reason, created_at FROM post_reports")
            reports = [dict(r) for r in cur.fetchall()]

            spam_alerts = detect_spam_accounts_and_posts(members, posts, follows, reports)

            # Additional anomaly detectors (abnormal voting bursts, reported posts, PDF failures, pipeline manifest issues)
            cur.execute(
                """
                SELECT pv.user_id, COALESCE(up.full_name, pv.user_id) AS full_name,
                       COUNT(*)::INT AS votes_24h, COUNT(DISTINCT pv.post_id)::INT AS distinct_posts
                FROM post_votes pv
                LEFT JOIN user_profiles up ON up.user_id = pv.user_id
                WHERE pv.created_at >= NOW() - INTERVAL '24 hours'
                GROUP BY pv.user_id, up.full_name
                HAVING COUNT(*) >= 15
                """
            )
            for vr in cur.fetchall():
                spam_alerts.append(
                    {
                        "alert_key": f"vote_burst_user:{vr['user_id']}",
                        "alert_type": "abnormal_voting",
                        "severity": "medium",
                        "target_type": "user",
                        "target_id": str(vr["user_id"]),
                        "title": f"Abnormal voting velocity on '{vr['full_name']}'",
                        "reason": f"Cast {vr['votes_24h']} upvotes across {vr['distinct_posts']} posts within 24 hours.",
                        "evidence": dict(vr),
                    }
                )

            cur.execute(
                """
                SELECT pr.post_id, up.title, COUNT(*)::INT AS report_count,
                       STRING_AGG(DISTINCT pr.reason, '; ') AS reasons
                FROM post_reports pr
                INNER JOIN university_posts up ON up.id = pr.post_id
                GROUP BY pr.post_id, up.title
                """
            )
            for rr in cur.fetchall():
                spam_alerts.append(
                    {
                        "alert_key": f"reported_post:{rr['post_id']}",
                        "alert_type": "reported_content",
                        "severity": "high" if int(rr["report_count"]) >= 3 else "medium",
                        "target_type": "post",
                        "target_id": str(rr["post_id"]),
                        "title": f"Community report on post #{rr['post_id']}: '{str(rr['title'])[:70]}'",
                        "reason": f"{rr['report_count']} user report(s): {rr['reasons']}",
                        "evidence": dict(rr),
                    }
                )

            cur.execute(
                """
                SELECT id, title, source, processing_error
                FROM papers
                WHERE processing_status = 'failed'
                ORDER BY created_at DESC
                LIMIT 20
                """
            )
            for pf in cur.fetchall():
                spam_alerts.append(
                    {
                        "alert_key": f"pdf_failure:{pf['id']}",
                        "alert_type": "pdf_processing_failure",
                        "severity": "high",
                        "target_type": "paper",
                        "target_id": str(pf["id"]),
                        "title": f"PDF processing failure on paper #{pf['id']}: '{str(pf['title'])[:70]}'",
                        "reason": str(pf.get("processing_error") or "Extraction or embedding failed during ingestion."),
                        "evidence": {"paper_id": int(pf["id"]), "source": pf.get("source")},
                    }
                )

            manifest_path = Path("data/commons/collection_manifest.json")
            if manifest_path.is_file():
                try:
                    mdata = json.loads(manifest_path.read_text(encoding="utf-8"))
                    s2_errs = (mdata.get("scholarly_fetch") or {}).get("semantic_scholar", {}).get("statuses") or []
                    if s2_errs:
                        spam_alerts.append(
                            {
                                "alert_key": "pipeline_job:semantic_scholar_status",
                                "alert_type": "pipeline_job_failure",
                                "severity": "low",
                                "target_type": "pipeline",
                                "target_id": "semantic_scholar",
                                "title": "External ingestion warning: Semantic Scholar rate-limit/status",
                                "reason": f"Recorded connector status during last collection: {'; '.join(str(x) for x in s2_errs[:3])}",
                                "evidence": {"statuses": s2_errs[:5]},
                            }
                        )
                except Exception:
                    pass

            # Upsert spike & spam alerts into `monitoring_alerts` preserving existing admin review decisions!
            all_alerts = list(spam_alerts)
            for ep in trends_data["spike_episodes"]:
                akey = "spike:" + hashlib.sha1(f"{ep['topic']}|{ep['window_start']}".encode("utf-8")).hexdigest()[:12]
                all_alerts.append(
                    {
                        "alert_key": akey,
                        "alert_type": "topic_spike",
                        "severity": "high" if ep["z_score"] >= 4.0 else "medium",
                        "target_type": "topic",
                        "target_id": ep["topic"],
                        "title": f"Topic surge: '{ep['topic']}' ({ep['growth_ratio']}x baseline)",
                        "reason": f"Sliding-window z-score {ep['z_score']} ({ep['spike_count']} events vs {ep['baseline_mean']} baseline mean) during {ep['window_start']}..{ep['window_end']}.",
                        "evidence": ep,
                    }
                )

            if department is None:
                active_keys = [a["alert_key"] for a in all_alerts]
                if active_keys:
                    cur.execute(
                        "DELETE FROM monitoring_alerts WHERE status = 'open' AND NOT (alert_key = ANY(%s))",
                        (active_keys,),
                    )
                else:
                    cur.execute("DELETE FROM monitoring_alerts WHERE status = 'open'")

            for al in all_alerts:
                cur.execute(
                    """
                    INSERT INTO monitoring_alerts (alert_key, alert_type, severity, target_type, target_id, title, reason, evidence)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (alert_key) DO UPDATE SET
                        severity = EXCLUDED.severity,
                        title = EXCLUDED.title,
                        reason = EXCLUDED.reason,
                        evidence = EXCLUDED.evidence
                    """,
                    (
                        al["alert_key"],
                        al["alert_type"],
                        al["severity"],
                        al["target_type"],
                        al["target_id"],
                        al["title"],
                        al["reason"],
                        Jsonb(al["evidence"]),
                    ),
                )

            cur.execute("DELETE FROM trend_snapshots WHERE window_days = %s AND department = %s", (window_days, department or "ALL"))
            for row in trends_data["trending_topics"]:
                cur.execute(
                    """
                    INSERT INTO trend_snapshots (window_days, topic, department, current_count, baseline_mean, baseline_std, z_score, growth_ratio, is_spike)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        window_days,
                        row["topic"],
                        department or row["department"] or "ALL",
                        row["window_count"],
                        row.get("baseline_mean") or 0.0,
                        0.0,
                        row["z_score"],
                        row["growth_ratio"],
                        row["is_spike"],
                    ),
                )
        conn.commit()
    return trends_data


def list_monitoring_alerts(
    store: Any,
    *,
    status: str | None = None,
    severity: str | None = None,
    alert_type: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    with store._connect(with_vector=False) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS cnt FROM monitoring_alerts")
            if int(cur.fetchone()["cnt"]) == 0:
                refresh_trends_and_monitoring(store)
            clauses = ["1=1"]
            params: list[Any] = []
            if status:
                clauses.append("status = %s")
                params.append(status)
            if severity:
                clauses.append("severity = %s")
                params.append(severity)
            if alert_type:
                clauses.append("alert_type = %s")
                params.append(alert_type)
            params.append(limit)
            cur.execute(
                f"""
                SELECT id, alert_key, alert_type, severity, target_type, target_id,
                       title, reason, evidence, status, moderation_notes,
                       COALESCE(action_history, '[]'::jsonb) AS action_history,
                       reviewed_by_user_id, reviewed_at, created_at
                FROM monitoring_alerts
                WHERE {' AND '.join(clauses)}
                ORDER BY
                    CASE status WHEN 'open' THEN 0 WHEN 'investigated' THEN 1 WHEN 'reviewed_confirmed' THEN 2 WHEN 'resolved' THEN 3 ELSE 4 END,
                    CASE severity WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END,
                    created_at DESC
                LIMIT %s
                """,
                tuple(params),
            )
            rows = []
            for r in cur.fetchall():
                item = dict(r)
                for ts_col in ("reviewed_at", "created_at"):
                    if hasattr(item.get(ts_col), "isoformat"):
                        item[ts_col] = item[ts_col].isoformat()
                rows.append(item)
            return rows


def review_monitoring_alert(
    store: Any,
    alert_id: int,
    *,
    reviewer_user_id: str,
    status: str,
    moderation_notes: str | None = None,
) -> dict[str, Any] | None:
    """Admin review workflow (never auto-punishes users without human confirmation)."""
    clean_note = (moderation_notes or "").strip() or None
    history_entry = {
        "status": status,
        "admin_user_id": reviewer_user_id,
        "note": clean_note,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    with store._connect(with_vector=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE monitoring_alerts
                SET status = %s,
                    moderation_notes = COALESCE(%s, moderation_notes),
                    action_history = COALESCE(action_history, '[]'::jsonb) || %s::jsonb,
                    reviewed_by_user_id = %s,
                    reviewed_at = NOW()
                WHERE id = %s
                RETURNING id, alert_key, alert_type, severity, target_type, target_id,
                          title, reason, evidence, status, moderation_notes,
                          COALESCE(action_history, '[]'::jsonb) AS action_history,
                          reviewed_by_user_id, reviewed_at, created_at
                """,
                (status, clean_note, json.dumps([history_entry]), reviewer_user_id, alert_id),
            )
            row = cur.fetchone()
            if not row:
                return None
            if row["target_type"] == "member" and str(row["target_id"]).isdigit():
                new_flag = "confirmed_spam" if status in ("reviewed_confirmed", "resolved") else "clear"
                cur.execute(
                    "UPDATE university_members SET spam_review_status = %s WHERE id = %s",
                    (new_flag, int(row["target_id"])),
                )
        conn.commit()
    item = dict(row)
    for ts_col in ("reviewed_at", "created_at"):
        if hasattr(item.get(ts_col), "isoformat"):
            item[ts_col] = item[ts_col].isoformat()
    return item
