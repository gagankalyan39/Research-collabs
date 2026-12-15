"""F9 Institutional Analytics Dashboard engine combining PostgreSQL views & DuckDB Parquet OLAP."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import duckdb

from research_pipeline.mining.citation_graph import compute_and_store_pagerank


def _duckdb_parquet_summary(commons_dir: Path) -> dict[str, Any]:
    """Run columnar OLAP queries directly over `data/commons/*.parquet` with DuckDB when present."""
    events_pq = commons_dir / "activity_events.parquet"
    saves_pq = commons_dir / "library_saves.parquet"
    members_pq = commons_dir / "university_members.parquet"
    papers_pq = commons_dir / "papers_catalog.parquet"
    citations_pq = commons_dir / "paper_citations.parquet"
    if not (events_pq.is_file() and saves_pq.is_file() and members_pq.is_file()):
        return {"duckdb_enabled": False}

    con = duckdb.connect(":memory:")
    try:
        ev_sql = str(events_pq.resolve()).replace("'", "''")
        mem_sql = str(members_pq.resolve()).replace("'", "''")
        weekly_rows = con.execute(
            f"""
            SELECT
                strftime(CAST(created_at AS TIMESTAMPTZ), '%Y-%W') AS year_week,
                COUNT(*) FILTER (WHERE event_type = 'view') AS views,
                COUNT(*) FILTER (WHERE event_type = 'search') AS searches,
                COUNT(*) FILTER (WHERE event_type = 'save') AS saves,
                COUNT(DISTINCT member_id) AS unique_members,
                COUNT(*) AS total_events
            FROM read_parquet('{ev_sql}')
            GROUP BY 1
            ORDER BY 1 ASC
            """
        ).fetchall()
        dept_saves_sql = str(saves_pq.resolve()).replace("'", "''")
        dept_olap = con.execute(
            f"""
            SELECT
                m.department,
                COUNT(DISTINCT m.id) AS members,
                COUNT(s.id) AS parquet_saves
            FROM read_parquet('{mem_sql}') m
            LEFT JOIN read_parquet('{dept_saves_sql}') s ON m.id = s.member_id
            GROUP BY 1
            ORDER BY 3 DESC
            """
        ).fetchall()
        paper_sources: list[dict[str, Any]] = []
        if papers_pq.is_file():
            pq_p = str(papers_pq.resolve()).replace("'", "''")
            paper_sources = [
                {"source": r[0], "papers": int(r[1])}
                for r in con.execute(f"SELECT source, COUNT(*) FROM read_parquet('{pq_p}') GROUP BY 1 ORDER BY 2 DESC").fetchall()
            ]
        citation_summary: dict[str, int] | None = None
        if citations_pq.is_file():
            pq_c = str(citations_pq.resolve()).replace("'", "''")
            crow = con.execute(
                f"SELECT COUNT(*) AS total, COUNT(*) FILTER (WHERE is_internal) AS internal_edges FROM read_parquet('{pq_c}')"
            ).fetchone()
            if crow:
                citation_summary = {"total_edges": int(crow[0]), "internal_edges": int(crow[1])}
        return {
            "duckdb_enabled": True,
            "weekly_activity_series": [
                {
                    "week": r[0],
                    "views": int(r[1]),
                    "searches": int(r[2]),
                    "saves": int(r[3]),
                    "unique_members": int(r[4]),
                    "total": int(r[5]),
                }
                for r in weekly_rows
            ],
            "parquet_department_saves": [
                {"department": r[0], "members": int(r[1]), "saves": int(r[2])}
                for r in dept_olap
            ],
            "parquet_paper_sources": paper_sources,
            "parquet_citations": citation_summary,
        }
    finally:
        con.close()


class InstitutionalAnalyticsService:
    """Computes F9 University, Department, Topic, Collaboration, Paper & Hierarchical Drill-Down views."""

    def __init__(self, store: Any, commons_dir: Path) -> None:
        self.store = store
        self.commons_dir = commons_dir

    def get_dashboard(
        self,
        *,
        department: str | None = None,
        topic: str | None = None,
        member_id: int | None = None,
        date_range: str | None = "all",
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> dict[str, Any]:
        """Return full F9 analytics overview (with optional date/dept/topic filters) plus drill-down."""
        from research_pipeline.analytics.admin_intelligence import resolve_filter_window

        win = resolve_filter_window(date_range=date_range, date_from=date_from, date_to=date_to)
        start_dt, end_dt = win["start_dt"], win["end_dt"]
        clean_dept = department.strip().upper() if department and department.strip() else None
        clean_topic = topic.strip().lower() if topic and topic.strip() else None

        with self.store._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) AS cnt FROM paper_graph_metrics")
                if int(cur.fetchone()["cnt"]) == 0:
                    compute_and_store_pagerank(self.store)

                # A. University Overview KPIs (live PostgreSQL queries honoring optional date/dept/topic filters)
                cur.execute(
                    """
                    SELECT
                        (
                            SELECT COUNT(*) FROM user_profiles u
                            WHERE (CAST(%s AS TEXT) IS NULL OR UPPER(COALESCE(u.department, '')) = CAST(%s AS TEXT))
                              AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR u.created_at >= CAST(%s AS TIMESTAMPTZ))
                              AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR u.created_at <= CAST(%s AS TIMESTAMPTZ))
                        )::INT AS registered_accounts,
                        (
                            SELECT COUNT(*) FROM university_members m
                            WHERE LOWER(m.email) NOT LIKE 'promo.acct%%'
                              AND (CAST(%s AS TEXT) IS NULL OR UPPER(m.department) = CAST(%s AS TEXT))
                              AND (CAST(%s AS TEXT) IS NULL OR LOWER(m.interests::text) LIKE '%%' || CAST(%s AS TEXT) || '%%')
                        )::INT AS total_members,
                        (
                            SELECT COUNT(DISTINCT ae.member_id)
                            FROM activity_events ae
                            INNER JOIN university_members m ON m.id = ae.member_id
                            WHERE LOWER(m.email) NOT LIKE 'promo.acct%%'
                              AND (CAST(%s AS TEXT) IS NULL OR UPPER(m.department) = CAST(%s AS TEXT))
                              AND (CAST(%s AS TEXT) IS NULL OR LOWER(COALESCE(ae.topic, '')) = CAST(%s AS TEXT))
                              AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR ae.created_at >= CAST(%s AS TIMESTAMPTZ))
                              AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR ae.created_at <= CAST(%s AS TIMESTAMPTZ))
                        )::INT AS active_members,
                        (
                            SELECT COUNT(*) FROM university_members m
                            WHERE LOWER(m.email) NOT LIKE 'promo.acct%%'
                              AND LOWER(m.role) = 'student'
                              AND (CAST(%s AS TEXT) IS NULL OR UPPER(m.department) = CAST(%s AS TEXT))
                        )::INT AS total_students,
                        (
                            SELECT COUNT(*) FROM university_members m
                            WHERE LOWER(m.email) NOT LIKE 'promo.acct%%'
                              AND LOWER(m.role) IN ('faculty', 'researcher')
                              AND (CAST(%s AS TEXT) IS NULL OR UPPER(m.department) = CAST(%s AS TEXT))
                        )::INT AS total_faculty_and_researchers,
                        (
                            SELECT COUNT(*) FROM papers p
                            LEFT JOIN dim_paper dp ON dp.paper_id = p.id
                            WHERE p.visibility = 'public'
                              AND (CAST(%s AS TEXT) IS NULL OR UPPER(COALESCE(dp.department_tag, COALESCE(p.extra_metadata->>'department', ''))) = CAST(%s AS TEXT))
                              AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR p.created_at >= CAST(%s AS TIMESTAMPTZ))
                              AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR p.created_at <= CAST(%s AS TIMESTAMPTZ))
                        )::INT AS total_papers,
                        (
                            SELECT COUNT(*) FROM papers p
                            WHERE p.source IN ('local', 'university_library')
                              AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR p.created_at >= CAST(%s AS TIMESTAMPTZ))
                              AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR p.created_at <= CAST(%s AS TIMESTAMPTZ))
                        )::INT AS uploaded_pdfs,
                        (
                            (
                                SELECT COUNT(*) FROM library_saves ls
                                INNER JOIN university_members m ON m.id = ls.member_id
                                WHERE (CAST(%s AS TEXT) IS NULL OR UPPER(m.department) = CAST(%s AS TEXT))
                                  AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR ls.created_at >= CAST(%s AS TIMESTAMPTZ))
                                  AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR ls.created_at <= CAST(%s AS TIMESTAMPTZ))
                            ) +
                            (
                                SELECT COUNT(*) FROM user_saved_items usi
                                WHERE (CAST(%s AS TIMESTAMPTZ) IS NULL OR usi.created_at >= CAST(%s AS TIMESTAMPTZ))
                                  AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR usi.created_at <= CAST(%s AS TIMESTAMPTZ))
                            )
                        )::INT AS total_library_saves,
                        (
                            SELECT COUNT(*) FROM university_posts p
                            WHERE p.is_deleted = FALSE
                              AND (CAST(%s AS TEXT) IS NULL OR UPPER(p.department) = CAST(%s AS TEXT))
                              AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR p.created_at >= CAST(%s AS TIMESTAMPTZ))
                              AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR p.created_at <= CAST(%s AS TIMESTAMPTZ))
                        )::INT AS total_posts,
                        (
                            SELECT COUNT(*) FROM university_comments uc
                            INNER JOIN university_members cm ON cm.id = uc.author_id
                            WHERE (CAST(%s AS TEXT) IS NULL OR UPPER(cm.department) = CAST(%s AS TEXT))
                              AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR uc.created_at >= CAST(%s AS TIMESTAMPTZ))
                              AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR uc.created_at <= CAST(%s AS TIMESTAMPTZ))
                        )::INT AS total_comments,
                        (
                            SELECT COUNT(*) FROM groups g
                            WHERE (CAST(%s AS TEXT) IS NULL OR UPPER(COALESCE(g.department, '')) = CAST(%s AS TEXT))
                        )::INT AS total_groups,
                        (
                            SELECT COUNT(*) FROM member_follows mf
                            INNER JOIN university_members fm ON fm.id = mf.follower_id
                            WHERE (CAST(%s AS TEXT) IS NULL OR UPPER(fm.department) = CAST(%s AS TEXT))
                        )::INT AS total_follows,
                        (
                            (
                                SELECT COUNT(*) FROM activity_events ae
                                INNER JOIN university_members am ON am.id = ae.member_id
                                WHERE (CAST(%s AS TEXT) IS NULL OR UPPER(am.department) = CAST(%s AS TEXT))
                                  AND (CAST(%s AS TEXT) IS NULL OR LOWER(COALESCE(ae.topic, '')) = CAST(%s AS TEXT))
                                  AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR ae.created_at >= CAST(%s AS TIMESTAMPTZ))
                                  AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR ae.created_at <= CAST(%s AS TIMESTAMPTZ))
                            ) +
                            (
                                SELECT COUNT(*) FROM user_activity ua
                                WHERE (CAST(%s AS TIMESTAMPTZ) IS NULL OR ua.created_at >= CAST(%s AS TIMESTAMPTZ))
                                  AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR ua.created_at <= CAST(%s AS TIMESTAMPTZ))
                            )
                        )::INT AS total_events,
                        (
                            SELECT COUNT(*) FROM (
                                SELECT DISTINCT LEAST(c.author_id, p.author_id) AS a, GREATEST(c.author_id, p.author_id) AS b
                                FROM university_comments c
                                INNER JOIN university_members cm ON cm.id = c.author_id
                                INNER JOIN university_posts p ON p.id = c.post_id AND p.is_deleted = FALSE
                                INNER JOIN university_members am ON am.id = p.author_id
                                WHERE c.author_id <> p.author_id
                                  AND UPPER(cm.department) <> UPPER(am.department)
                                  AND (CAST(%s AS TEXT) IS NULL OR UPPER(cm.department) = CAST(%s AS TEXT) OR UPPER(am.department) = CAST(%s AS TEXT))
                                  AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR c.created_at >= CAST(%s AS TIMESTAMPTZ))
                                  AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR c.created_at <= CAST(%s AS TIMESTAMPTZ))
                            ) x
                        )::INT AS cross_department_collaborations
                    """,
                    (
                        clean_dept, clean_dept, start_dt, start_dt, end_dt, end_dt,
                        clean_dept, clean_dept, clean_topic, clean_topic,
                        clean_dept, clean_dept, clean_topic, clean_topic, start_dt, start_dt, end_dt, end_dt,
                        clean_dept, clean_dept,
                        clean_dept, clean_dept,
                        clean_dept, clean_dept, start_dt, start_dt, end_dt, end_dt,
                        start_dt, start_dt, end_dt, end_dt,
                        clean_dept, clean_dept, start_dt, start_dt, end_dt, end_dt,
                        start_dt, start_dt, end_dt, end_dt,
                        clean_dept, clean_dept, start_dt, start_dt, end_dt, end_dt,
                        clean_dept, clean_dept, start_dt, start_dt, end_dt, end_dt,
                        clean_dept, clean_dept,
                        clean_dept, clean_dept,
                        clean_dept, clean_dept, clean_topic, clean_topic, start_dt, start_dt, end_dt, end_dt,
                        start_dt, start_dt, end_dt, end_dt,
                        clean_dept, clean_dept, clean_dept, start_dt, start_dt, end_dt, end_dt,
                    ),
                )
                overview = dict(cur.fetchone())

                # Activity over time by month (respecting optional dept/topic/date filters)
                cur.execute(
                    """
                    SELECT
                        TO_CHAR(DATE_TRUNC('month', ae.created_at), 'YYYY-MM') AS month,
                        COUNT(*) FILTER (WHERE ae.event_type = 'view') AS views,
                        COUNT(*) FILTER (WHERE ae.event_type = 'search') AS searches,
                        COUNT(*) FILTER (WHERE ae.event_type = 'save') AS saves,
                        COUNT(*) AS total
                    FROM activity_events ae
                    INNER JOIN university_members m ON m.id = ae.member_id
                    WHERE (CAST(%s AS TEXT) IS NULL OR UPPER(m.department) = CAST(%s AS TEXT))
                      AND (CAST(%s AS TEXT) IS NULL OR LOWER(COALESCE(ae.topic, '')) = CAST(%s AS TEXT))
                      AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR ae.created_at >= CAST(%s AS TIMESTAMPTZ))
                      AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR ae.created_at <= CAST(%s AS TIMESTAMPTZ))
                    GROUP BY 1
                    ORDER BY 1 ASC
                    """,
                    (clean_dept, clean_dept, clean_topic, clean_topic, start_dt, start_dt, end_dt, end_dt),
                )
                activity_by_month = [dict(r) for r in cur.fetchall()]

                # B. Department Analytics
                cur.execute(
                    """
                    SELECT
                        m.department,
                        COUNT(DISTINCT m.id) AS members,
                        (SELECT COUNT(*) FROM university_posts p WHERE p.department = m.department AND p.is_deleted = FALSE) AS posts,
                        (SELECT COUNT(*) FROM university_comments uc INNER JOIN university_members cm ON cm.id = uc.author_id WHERE cm.department = m.department) AS comments,
                        (SELECT COUNT(*) FROM library_saves ls INNER JOIN university_members lm ON lm.id = ls.member_id WHERE lm.department = m.department) AS saves,
                        (SELECT COUNT(*) FROM activity_events ae INNER JOIN university_members am ON am.id = ae.member_id WHERE am.department = m.department) AS events
                    FROM university_members m
                    WHERE LOWER(m.email) NOT LIKE 'promo.acct%%'
                    GROUP BY m.department
                    ORDER BY events DESC
                    """
                )
                departments = [dict(r) for r in cur.fetchall()]

                # Department x Department collaboration / follow matrix
                cur.execute(
                    """
                    SELECT
                        f.department AS from_dept,
                        t.department AS to_dept,
                        COUNT(*) AS weight
                    FROM member_follows mf
                    INNER JOIN university_members f ON f.id = mf.follower_id
                    INNER JOIN university_members t ON t.id = mf.followee_id
                    WHERE LOWER(f.email) NOT LIKE 'promo.acct%%'
                      AND LOWER(t.email) NOT LIKE 'promo.acct%%'
                    GROUP BY f.department, t.department
                    ORDER BY weight DESC
                    """
                )
                cross_dept_matrix = [dict(r) for r in cur.fetchall()]

                # C. Research Topic Analytics (top topics + department-topic breakdown + co-occurring topics)
                cur.execute(
                    """
                    SELECT
                        LOWER(ae.topic) AS topic,
                        COUNT(*) AS total_events,
                        COUNT(DISTINCT ae.member_id) AS unique_members
                    FROM activity_events ae
                    WHERE ae.topic IS NOT NULL
                    GROUP BY 1
                    ORDER BY total_events DESC
                    LIMIT 20
                    """
                )
                top_topics = [dict(r) for r in cur.fetchall()]

                cur.execute(
                    """
                    SELECT
                        i1.name AS topic_a,
                        i2.name AS topic_b,
                        COUNT(*) AS shared_posts
                    FROM post_interests pi1
                    INNER JOIN post_interests pi2 ON pi1.post_id = pi2.post_id AND pi1.interest_id < pi2.interest_id
                    INNER JOIN interests i1 ON i1.id = pi1.interest_id
                    INNER JOIN interests i2 ON i2.id = pi2.interest_id
                    GROUP BY 1, 2
                    ORDER BY shared_posts DESC
                    LIMIT 16
                    """
                )
                topic_relationships = [dict(r) for r in cur.fetchall()]

                # D. Collaboration Network (cross-department top connected researchers & edges)
                cur.execute(
                    """
                    SELECT
                        f.id AS source_id, f.name AS source_name, f.department AS source_dept,
                        t.id AS target_id, t.name AS target_name, t.department AS target_dept
                    FROM member_follows mf
                    INNER JOIN university_members f ON f.id = mf.follower_id
                    INNER JOIN university_members t ON t.id = mf.followee_id
                    WHERE f.department <> t.department
                      AND LOWER(f.email) NOT LIKE 'promo.acct%%'
                      AND LOWER(t.email) NOT LIKE 'promo.acct%%'
                    LIMIT 80
                    """
                )
                cross_dept_links = [dict(r) for r in cur.fetchall()]

                # E. Paper Analytics (most saved, most discussed, most viewed, top citation PageRank)
                cur.execute(
                    """
                    SELECT
                        p.id AS paper_id, p.title, p.source, p.published_year,
                        COUNT(DISTINCT ls.id) AS save_count,
                        COUNT(DISTINCT up.id) AS post_count,
                        COUNT(DISTINCT ae.id) FILTER (WHERE ae.event_type = 'view') AS view_count,
                        COALESCE(MAX(pgm.pagerank), 0.0) AS pagerank,
                        COALESCE(MAX(pgm.in_degree), 0) AS citation_in_degree
                    FROM papers p
                    LEFT JOIN library_saves ls ON ls.paper_id = p.id
                    LEFT JOIN university_posts up ON up.paper_id = p.id AND up.is_deleted = FALSE
                    LEFT JOIN activity_events ae ON ae.paper_id = p.id
                    LEFT JOIN paper_graph_metrics pgm ON pgm.paper_id = p.id
                    WHERE p.visibility = 'public'
                    GROUP BY p.id
                    ORDER BY save_count DESC, post_count DESC, view_count DESC
                    LIMIT 12
                    """
                )
                top_papers = [dict(r) for r in cur.fetchall()]

                cur.execute(
                    """
                    SELECT
                        p.id AS paper_id, p.title, p.source, p.published_year,
                        pgm.pagerank, pgm.in_degree, pgm.out_degree
                    FROM paper_graph_metrics pgm
                    INNER JOIN papers p ON p.id = pgm.paper_id
                    WHERE p.visibility = 'public'
                    ORDER BY pgm.pagerank DESC, pgm.in_degree DESC
                    LIMIT 10
                    """
                )
                top_pagerank_papers = [dict(r) for r in cur.fetchall()]

        duck_summary = _duckdb_parquet_summary(self.commons_dir)
        drilldown = self.drilldown(
            department=department,
            topic=topic,
            member_id=member_id,
            date_range=date_range,
            date_from=date_from,
            date_to=date_to,
        )
        live_platform_state = self._live_platform_state()

        return {
            "filters": {
                "department": clean_dept,
                "topic": clean_topic,
                "date_range": win["date_range"],
                "date_from": win["date_from"],
                "date_to": win["date_to"],
            },
            "overview": overview,
            "activity_by_month": activity_by_month,
            "departments": departments,
            "cross_department_matrix": cross_dept_matrix,
            "top_topics": top_topics,
            "topic_relationships": topic_relationships,
            "cross_department_collaboration_links": cross_dept_links,
            "top_papers": top_papers,
            "top_pagerank_papers": top_pagerank_papers,
            "duckdb_lakehouse": duck_summary,
            "drilldown": drilldown,
            "live_platform_state": live_platform_state,
        }

    def drilldown(
        self,
        *,
        department: str | None = None,
        topic: str | None = None,
        member_id: int | None = None,
        date_range: str | None = "all",
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> dict[str, Any]:
        """Hierarchical Drill-Down: University -> Department -> Topic -> Member."""
        from research_pipeline.analytics.admin_intelligence import resolve_filter_window

        win = resolve_filter_window(date_range=date_range, date_from=date_from, date_to=date_to)
        start_dt, end_dt = win["start_dt"], win["end_dt"]
        clean_dept = department.strip().upper() if department and department.strip() else None
        clean_topic = topic.strip().lower() if topic and topic.strip() else None

        with self.store._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                # Level 1 -> 2: Departments (or selected department summary)
                cur.execute(
                    """
                    SELECT
                        m.department,
                        COUNT(DISTINCT m.id) AS members,
                        COUNT(ae.id) FILTER (
                            WHERE (CAST(%s AS TIMESTAMPTZ) IS NULL OR ae.created_at >= CAST(%s AS TIMESTAMPTZ))
                              AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR ae.created_at <= CAST(%s AS TIMESTAMPTZ))
                        ) AS events
                    FROM university_members m
                    LEFT JOIN activity_events ae ON ae.member_id = m.id
                    WHERE LOWER(m.email) NOT LIKE 'promo.acct%%'
                      AND (CAST(%s AS TEXT) IS NULL OR UPPER(m.department) = CAST(%s AS TEXT))
                    GROUP BY m.department
                    ORDER BY events DESC
                    """,
                    (start_dt, start_dt, end_dt, end_dt, clean_dept, clean_dept),
                )
                dept_level = [dict(r) for r in cur.fetchall()]

                # Level 3: Topics within selected Department (or University-wide)
                cur.execute(
                    """
                    SELECT
                        LOWER(ae.topic) AS topic,
                        COUNT(*) AS events,
                        COUNT(DISTINCT ae.member_id) AS members
                    FROM activity_events ae
                    INNER JOIN university_members m ON m.id = ae.member_id
                    WHERE ae.topic IS NOT NULL
                      AND LOWER(m.email) NOT LIKE 'promo.acct%%'
                      AND (CAST(%s AS TEXT) IS NULL OR UPPER(m.department) = CAST(%s AS TEXT))
                      AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR ae.created_at >= CAST(%s AS TIMESTAMPTZ))
                      AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR ae.created_at <= CAST(%s AS TIMESTAMPTZ))
                    GROUP BY 1
                    ORDER BY events DESC
                    LIMIT 25
                    """,
                    (clean_dept, clean_dept, start_dt, start_dt, end_dt, end_dt),
                )
                topic_level = [dict(r) for r in cur.fetchall()]

                # Level 4: Members within selected Department + Topic
                cur.execute(
                    """
                    SELECT
                        m.id, m.name, m.role, m.department, m.interests,
                        COUNT(DISTINCT ls.id) AS saves,
                        COUNT(DISTINCT up.id) AS posts,
                        COUNT(DISTINCT ae.id) AS matching_events
                    FROM university_members m
                    LEFT JOIN library_saves ls ON ls.member_id = m.id
                    LEFT JOIN university_posts up ON up.author_id = m.id AND up.is_deleted = FALSE
                    LEFT JOIN activity_events ae ON ae.member_id = m.id
                        AND (CAST(%s AS TEXT) IS NULL OR LOWER(COALESCE(ae.topic, '')) = CAST(%s AS TEXT))
                        AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR ae.created_at >= CAST(%s AS TIMESTAMPTZ))
                        AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR ae.created_at <= CAST(%s AS TIMESTAMPTZ))
                    WHERE LOWER(m.email) NOT LIKE 'promo.acct%%'
                      AND (CAST(%s AS TEXT) IS NULL OR UPPER(m.department) = CAST(%s AS TEXT))
                      AND (
                        CAST(%s AS TEXT) IS NULL
                        OR LOWER(m.interests::text) LIKE '%%' || CAST(%s AS TEXT) || '%%'
                        OR EXISTS (
                            SELECT 1 FROM activity_events ae2
                            WHERE ae2.member_id = m.id AND LOWER(COALESCE(ae2.topic, '')) = CAST(%s AS TEXT)
                        )
                      )
                    GROUP BY m.id
                    ORDER BY matching_events DESC, saves DESC, posts DESC
                    LIMIT 30
                    """,
                    (
                        clean_topic, clean_topic, start_dt, start_dt, end_dt, end_dt,
                        clean_dept, clean_dept, clean_topic, clean_topic, clean_topic,
                    ),
                )
                member_level = [dict(r) for r in cur.fetchall()]

                # Topic detail level when `clean_topic` is selected (papers, discussions, researchers, trend, depts)
                topic_detail = None
                if clean_topic:
                    cur.execute(
                        """
                        SELECT p.id AS paper_id, p.title, p.source, p.published_year,
                               COALESCE(pgm.pagerank, 0.0) AS pagerank,
                               COUNT(DISTINCT ae.id)::INT AS topic_events
                        FROM papers p
                        LEFT JOIN paper_graph_metrics pgm ON pgm.paper_id = p.id
                        LEFT JOIN activity_events ae ON ae.paper_id = p.id AND LOWER(COALESCE(ae.topic, '')) = %s
                        WHERE p.visibility = 'public'
                          AND (
                            ae.id IS NOT NULL
                            OR LOWER(p.title) LIKE '%%' || %s || '%%'
                            OR LOWER(COALESCE(p.abstract, '')) LIKE '%%' || %s || '%%'
                          )
                        GROUP BY p.id, pgm.pagerank
                        ORDER BY topic_events DESC, pagerank DESC
                        LIMIT 10
                        """,
                        (clean_topic, clean_topic, clean_topic),
                    )
                    t_papers = [dict(r) for r in cur.fetchall()]

                    cur.execute(
                        """
                        SELECT up.id, up.title, up.department, up.upvotes, up.created_at,
                               m.name AS author_name
                        FROM university_posts up
                        INNER JOIN university_members m ON m.id = up.author_id
                        WHERE up.is_deleted = FALSE
                          AND (
                            LOWER(up.title) LIKE '%%' || %s || '%%'
                            OR LOWER(up.tags::text) LIKE '%%' || %s || '%%'
                            OR EXISTS (
                                SELECT 1 FROM post_interests pi
                                INNER JOIN interests i ON i.id = pi.interest_id
                                WHERE pi.post_id = up.id AND LOWER(i.name) LIKE '%%' || %s || '%%'
                            )
                          )
                          AND (CAST(%s AS TEXT) IS NULL OR UPPER(up.department) = CAST(%s AS TEXT))
                        ORDER BY up.upvotes DESC, up.created_at DESC
                        LIMIT 10
                        """,
                        (clean_topic, clean_topic, clean_topic, clean_dept, clean_dept),
                    )
                    t_posts = [dict(r) for r in cur.fetchall()]
                    for row in t_posts:
                        if hasattr(row.get("created_at"), "isoformat"):
                            row["created_at"] = row["created_at"].isoformat()

                    cur.execute(
                        """
                        SELECT TO_CHAR(DATE_TRUNC('month', ae.created_at), 'YYYY-MM') AS month,
                               COUNT(*)::INT AS events
                        FROM activity_events ae
                        INNER JOIN university_members m ON m.id = ae.member_id
                        WHERE LOWER(COALESCE(ae.topic, '')) = %s
                          AND (CAST(%s AS TEXT) IS NULL OR UPPER(m.department) = CAST(%s AS TEXT))
                        GROUP BY 1
                        ORDER BY 1 ASC
                        """,
                        (clean_topic, clean_dept, clean_dept),
                    )
                    t_series = [dict(r) for r in cur.fetchall()]

                    cur.execute(
                        """
                        SELECT m.department, COUNT(*)::INT AS events, COUNT(DISTINCT m.id)::INT AS members
                        FROM activity_events ae
                        INNER JOIN university_members m ON m.id = ae.member_id
                        WHERE LOWER(COALESCE(ae.topic, '')) = %s
                          AND LOWER(m.email) NOT LIKE 'promo.acct%%'
                        GROUP BY 1
                        ORDER BY 2 DESC
                        """,
                        (clean_topic,),
                    )
                    t_depts = [dict(r) for r in cur.fetchall()]

                    topic_detail = {
                        "topic": clean_topic,
                        "papers": t_papers,
                        "discussions": t_posts,
                        "researchers": member_level[:10],
                        "activity_over_time": t_series,
                        "department_distribution": t_depts,
                    }

                # Member detail leaf when `member_id` is selected (strictly permitted public research fields)
                member_detail = None
                if member_id is not None:
                    cur.execute(
                        """
                        SELECT id, name, email, role, department, interests, skills, topics,
                               homepage_url, publications_url, bio, joined_at
                        FROM university_members
                        WHERE id = %s
                        """,
                        (member_id,),
                    )
                    mrow = cur.fetchone()
                    if mrow:
                        cur.execute(
                            """
                            SELECT ls.collection_name, p.id AS paper_id, p.title, ls.created_at
                            FROM library_saves ls
                            INNER JOIN papers p ON p.id = ls.paper_id
                            WHERE ls.member_id = %s AND p.visibility = 'public'
                            ORDER BY ls.created_at DESC
                            LIMIT 10
                            """,
                            (member_id,),
                        )
                        saved_papers = [dict(r) for r in cur.fetchall()]
                        for row in saved_papers:
                            if hasattr(row.get("created_at"), "isoformat"):
                                row["created_at"] = row["created_at"].isoformat()
                        cur.execute(
                            """
                            SELECT id, title, department, upvotes, created_at
                            FROM university_posts
                            WHERE author_id = %s AND is_deleted = FALSE
                            ORDER BY created_at DESC
                            LIMIT 10
                            """,
                            (member_id,),
                        )
                        member_posts = [dict(r) for r in cur.fetchall()]
                        for row in member_posts:
                            if hasattr(row.get("created_at"), "isoformat"):
                                row["created_at"] = row["created_at"].isoformat()
                        cur.execute(
                            """
                            SELECT event_type, COUNT(*)::INT AS count
                            FROM activity_events
                            WHERE member_id = %s
                            GROUP BY 1
                            ORDER BY 2 DESC
                            """,
                            (member_id,),
                        )
                        activity_summary = [dict(r) for r in cur.fetchall()]
                        m_dict = dict(mrow)
                        if hasattr(m_dict.get("joined_at"), "isoformat"):
                            m_dict["joined_at"] = m_dict["joined_at"].isoformat()
                        member_detail = {
                            **m_dict,
                            "recent_saves": saved_papers,
                            "recent_posts": member_posts,
                            "activity_summary": activity_summary,
                        }

        return {
            "active_path": {
                "university": "XYZ University",
                "department": clean_dept,
                "topic": clean_topic,
                "member_id": member_id,
                "date_range": win["date_range"],
            },
            "departments": dept_level,
            "topics": topic_level,
            "members": member_level,
            "topic_detail": topic_detail,
            "member_detail": member_detail,
        }

    def _live_platform_state(self) -> dict[str, Any]:
        """Return privacy-safe live PostgreSQL operational telemetry across users, content, searches, and groups."""
        def _serialize_rows(rows: list[Any]) -> list[dict[str, Any]]:
            serialized: list[dict[str, Any]] = []
            for row in rows:
                item = dict(row)
                for ts_col in ("created_at", "blocked_at"):
                    if hasattr(item.get(ts_col), "isoformat"):
                        item[ts_col] = item[ts_col].isoformat()
                serialized.append(item)
            return serialized

        with self.store._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        (SELECT COUNT(*) FROM user_profiles) AS registered_accounts,
                        (SELECT COUNT(*) FROM user_profiles WHERE COALESCE(is_blocked, FALSE) = TRUE) AS blocked_accounts,
                        (SELECT COUNT(*) FROM user_sessions WHERE expires_at > NOW()) AS active_sessions,
                        (SELECT COUNT(*) FROM papers WHERE visibility = 'public') AS public_papers,
                        (SELECT COUNT(*) FROM papers WHERE visibility = 'shared') AS shared_papers,
                        (SELECT COUNT(*) FROM papers WHERE visibility = 'private') AS private_papers,
                        (SELECT COUNT(*) FROM friendships) AS friendships,
                        (SELECT COUNT(*) FROM friend_requests WHERE status = 'pending') AS pending_friend_requests,
                        (SELECT COUNT(*) FROM conversations) AS dm_conversations,
                        (SELECT COUNT(*) FROM messages) AS dm_messages,
                        (SELECT COUNT(*) FROM groups) AS groups_total,
                        (SELECT COUNT(*) FROM group_messages) AS group_messages,
                        (SELECT COUNT(*) FROM content_shares) AS content_shares,
                        (SELECT COUNT(*) FROM notifications) AS notifications_total,
                        (SELECT COUNT(*) FROM notifications WHERE NOT is_read) AS notifications_unread,
                        (SELECT COUNT(*) FROM chats) AS ai_chats,
                        (SELECT COUNT(*) FROM chat_messages) AS ai_chat_messages,
                        (SELECT COUNT(*) FROM external_search_cache) AS external_search_cache_entries
                    """
                )
                summary_row = cur.fetchone()
                summary = {k: int(v or 0) for k, v in dict(summary_row or {}).items()}

                cur.execute(
                    """
                    SELECT
                        up.user_id,
                        up.full_name,
                        up.email,
                        COALESCE(up.university_id, '') AS university_id,
                        COALESCE(up.department, '') AS department,
                        up.role,
                        COALESCE(up.is_blocked, FALSE) AS is_blocked,
                        up.blocked_reason,
                        up.blocked_at,
                        up.created_at,
                        (
                            SELECT COUNT(*)
                            FROM university_posts p
                            INNER JOIN university_members um ON um.id = p.author_id
                            WHERE um.user_id = up.user_id AND COALESCE(p.is_deleted, FALSE) = FALSE
                        )::INT AS posts_count,
                        (
                            SELECT COUNT(*)
                            FROM friendships f
                            WHERE f.user_low_id = up.user_id OR f.user_high_id = up.user_id
                        )::INT AS friends_count,
                        (
                            SELECT COUNT(*)
                            FROM user_sessions us
                            WHERE us.user_id = up.user_id AND us.expires_at > NOW()
                        )::INT AS active_sessions,
                        (
                            SELECT COUNT(*)
                            FROM user_activity ua
                            WHERE ua.user_id = up.user_id
                        )::INT AS activity_count,
                        (
                            SELECT COUNT(*)
                            FROM post_reports pr
                            INNER JOIN university_posts p ON p.id = pr.post_id
                            INNER JOIN university_members um ON um.id = p.author_id
                            WHERE um.user_id = up.user_id
                        )::INT AS reports_count
                    FROM user_profiles up
                    ORDER BY
                        CASE up.role WHEN 'admin' THEN 0 ELSE 1 END,
                        COALESCE(up.is_blocked, FALSE) DESC,
                        up.created_at DESC,
                        up.full_name ASC
                    LIMIT 200
                    """
                )
                registered_users = _serialize_rows(cur.fetchall())

                cur.execute(
                    """
                    SELECT
                        ua.id,
                        COALESCE(up.full_name, ua.user_id) AS full_name,
                        ua.action_type,
                        COALESCE(ua.target_type, '') AS target_type,
                        COALESCE(ua.target_id, '') AS target_id,
                        ua.created_at
                    FROM user_activity ua
                    LEFT JOIN user_profiles up ON up.user_id = ua.user_id
                    ORDER BY ua.created_at DESC, ua.id DESC
                    LIMIT 30
                    """
                )
                recent_user_activity = _serialize_rows(cur.fetchall())

                cur.execute(
                    """
                    SELECT
                        sh.id,
                        sh.query,
                        COALESCE(up.full_name, sh.user_id) AS full_name,
                        sh.result_counts,
                        sh.created_at
                    FROM user_search_history sh
                    LEFT JOIN user_profiles up ON up.user_id = sh.user_id
                    ORDER BY sh.created_at DESC, sh.id DESC
                    LIMIT 25
                    """
                )
                recent_searches = _serialize_rows(cur.fetchall())

                cur.execute(
                    """
                    SELECT
                        p.id,
                        CASE
                            WHEN p.visibility = 'private' THEN '[Private user document]'
                            ELSE p.title
                        END AS title,
                        COALESCE(p.source, 'upload') AS source,
                        COALESCE(p.visibility, 'public') AS visibility,
                        COALESCE(p.page_count, 0)::INT AS page_count,
                        p.created_at
                    FROM papers p
                    ORDER BY p.created_at DESC, p.id DESC
                    LIMIT 25
                    """
                )
                recent_uploads = _serialize_rows(cur.fetchall())

                cur.execute(
                    """
                    SELECT
                        g.id,
                        CASE
                            WHEN g.visibility = 'private' THEN CONCAT('[Private group #', g.id, ']')
                            ELSE g.name
                        END AS name,
                        COALESCE(g.visibility, 'public') AS visibility,
                        COALESCE(g.department, '') AS department,
                        COALESCE(up.full_name, g.owner_user_id) AS owner_name,
                        (SELECT COUNT(*) FROM group_members gm WHERE gm.group_id = g.id)::INT AS member_count,
                        (SELECT COUNT(*) FROM group_messages gms WHERE gms.group_id = g.id)::INT AS message_count
                    FROM groups g
                    LEFT JOIN user_profiles up ON up.user_id = g.owner_user_id
                    ORDER BY g.created_at DESC, g.id DESC
                    LIMIT 20
                    """
                )
                recent_groups = [dict(r) for r in cur.fetchall()]

        return {
            "summary": summary,
            "registered_users": registered_users,
            "recent_user_activity": recent_user_activity,
            "recent_searches": recent_searches,
            "recent_uploads": recent_uploads,
            "recent_groups": recent_groups,
        }
