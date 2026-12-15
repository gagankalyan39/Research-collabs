"""Citation graph construction & PageRank scoring using NetworkX (F5 Ranking)."""

from __future__ import annotations

import math
from typing import Any

import networkx as nx


def compute_citation_pagerank(
    papers: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    *,
    alpha: float = 0.85,
) -> list[dict[str, Any]]:
    """Build directed citation graph across library & cited works and compute normalized PageRank."""
    graph = nx.DiGraph()
    oa_to_paper: dict[str, int] = {}
    paper_prior: dict[str, float] = {}

    for p in papers:
        pid = int(p["id"])
        oa = str(p.get("openalex_id") or "").strip()
        key = oa or f"paper:{pid}"
        if oa:
            oa_to_paper[oa] = pid
        graph.add_node(key, paper_id=pid, openalex_id=oa or None)
        # Mild prior weight using external cited count if available in extra_metadata
        cited_hint = 0
        if isinstance(p.get("extra_metadata"), dict):
            cited_hint = int(p["extra_metadata"].get("cited_by_count") or 0)
        paper_prior[key] = 1.0 + math.log1p(max(0, cited_hint))

    for edge in edges:
        src = str(edge.get("citing_openalex_id") or "").strip()
        dst = str(edge.get("cited_openalex_id") or "").strip()
        if not src or not dst or src == dst:
            continue
        if src not in graph:
            graph.add_node(src, paper_id=edge.get("citing_paper_id"), openalex_id=src)
            paper_prior.setdefault(src, 1.0)
        if dst not in graph:
            graph.add_node(dst, paper_id=edge.get("cited_paper_id"), openalex_id=dst)
            paper_prior.setdefault(dst, 1.0)
        graph.add_edge(src, dst)

    if graph.number_of_nodes() == 0:
        return []

    prior_sum = sum(paper_prior.values()) or 1.0
    personalization = {k: v / prior_sum for k, v in paper_prior.items()}
    raw_pr = nx.pagerank(graph, alpha=alpha, personalization=personalization, max_iter=100, tol=1e-6)

    max_pr = max(raw_pr.values()) if raw_pr else 1.0
    min_pr = min(raw_pr.values()) if raw_pr else 0.0
    denom = max(max_pr - min_pr, 1e-12)

    results: list[dict[str, Any]] = []
    for node_key, pr_val in raw_pr.items():
        data = graph.nodes[node_key]
        pid = data.get("paper_id") or oa_to_paper.get(node_key)
        # Keep rows for all library papers + internal/high-cited citation hubs
        if pid is None and graph.in_degree(node_key) < 2:
            continue
        norm_pr = (pr_val - min_pr) / denom
        results.append(
            {
                "paper_key": node_key,
                "paper_id": int(pid) if pid is not None else None,
                "openalex_id": data.get("openalex_id"),
                "pagerank": round(float(norm_pr), 6),
                "in_degree": int(graph.in_degree(node_key)),
                "out_degree": int(graph.out_degree(node_key)),
            }
        )
    results.sort(key=lambda r: (-r["pagerank"], -r["in_degree"], r["paper_key"]))
    return results


def compute_and_store_pagerank(store: Any) -> dict[str, Any]:
    """Compute PageRank across `paper_citations` + `papers` and store in `paper_graph_metrics`."""
    with store._connect(with_vector=False) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id, openalex_id, extra_metadata FROM papers")
            papers = list(cur.fetchall())
            cur.execute(
                "SELECT citing_openalex_id, cited_openalex_id, citing_paper_id, cited_paper_id FROM paper_citations"
            )
            edges = list(cur.fetchall())

            metrics = compute_citation_pagerank(papers, edges)
            cur.execute("DELETE FROM paper_graph_metrics")
            if metrics:
                cur.executemany(
                    """
                    INSERT INTO paper_graph_metrics (paper_key, paper_id, openalex_id, pagerank, in_degree, out_degree, computed_at)
                    VALUES (%s, %s, %s, %s, %s, %s, NOW())
                    """,
                    [
                        (
                            m["paper_key"],
                            m["paper_id"],
                            m["openalex_id"],
                            m["pagerank"],
                            m["in_degree"],
                            m["out_degree"],
                        )
                        for m in metrics
                    ],
                )
        conn.commit()
    return {
        "nodes_scored": len(metrics),
        "citation_edges": len(edges),
        "library_papers_scored": sum(1 for m in metrics if m["paper_id"] is not None),
        "top_paper": metrics[0] if metrics else None,
    }
