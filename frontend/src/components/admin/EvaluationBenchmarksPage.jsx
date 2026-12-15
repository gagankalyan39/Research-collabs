import React, { useEffect, useState } from "react";
import { apiGet, apiPost, formatRelativeDate } from "../../api";
import { AdminBarChart } from "./AdminCharts";

function fmtMetric(val) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) {
    return "Not evaluated";
  }
  return `${(Number(val) * 100).toFixed(1)}%`;
}

export function EvaluationBenchmarksPage({ notify }) {
  const [reportBundle, setReportBundle] = useState(null);
  const [loading, setLoading] = useState(false);
  const [running, setRunning] = useState(false);

  const loadReports = () => {
    setLoading(true);
    apiGet("/evaluation/reports")
      .then(setReportBundle)
      .catch((e) => notify?.(e.message))
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    loadReports();
  }, []);

  const handleRunBenchmarks = async () => {
    setRunning(true);
    try {
      await apiPost("/evaluation/run", {});
      notify?.("Quantitative benchmark suite completed and stored in history.");
      loadReports();
    } catch (e) {
      notify?.(e.message);
    } finally {
      setRunning(false);
    }
  };

  const ev = reportBundle?.latest || null;
  const history = reportBundle?.history || [];

  const cards = ev
    ? [
        {
          title: "Search (Unified Hybrid vs Keyword Baseline)",
          rows: [
            ["Precision@5", fmtMetric(ev.search?.baseline_keyword?.precision_at_5), fmtMetric(ev.search?.hybrid_with_pagerank?.precision_at_5)],
            ["Recall@5", fmtMetric(ev.search?.baseline_keyword?.recall_at_5), fmtMetric(ev.search?.hybrid_with_pagerank?.recall_at_5)],
            ["MRR", fmtMetric(ev.search?.baseline_keyword?.mrr), fmtMetric(ev.search?.hybrid_with_pagerank?.mrr)],
            ["NDCG@5", fmtMetric(ev.search?.baseline_keyword?.ndcg_at_5), fmtMetric(ev.search?.hybrid_with_pagerank?.ndcg_at_5)],
          ],
        },
        {
          title: "Deduplication (MinHash+LSH vs Exact Match)",
          rows: [
            ["Precision", fmtMetric(ev.deduplication?.baseline_exact_match?.precision), fmtMetric(ev.deduplication?.minhash_lsh_plus_identifiers?.precision)],
            ["Recall", fmtMetric(ev.deduplication?.baseline_exact_match?.recall), fmtMetric(ev.deduplication?.minhash_lsh_plus_identifiers?.recall)],
            ["F1-Score", fmtMetric(ev.deduplication?.baseline_exact_match?.f1), fmtMetric(ev.deduplication?.minhash_lsh_plus_identifiers?.f1)],
          ],
        },
        {
          title: "Researcher Matching (Affinity vs Popularity)",
          rows: [
            ["Precision@5", fmtMetric(ev.author_and_researcher_matching?.researcher_matching?.baseline_popularity?.precision_at_5), fmtMetric(ev.author_and_researcher_matching?.researcher_matching?.affinity_matching?.precision_at_5)],
            ["Recall@5", fmtMetric(ev.author_and_researcher_matching?.researcher_matching?.baseline_popularity?.recall_at_5), fmtMetric(ev.author_and_researcher_matching?.researcher_matching?.affinity_matching?.recall_at_5)],
            ["Author Entity Recall", "—", fmtMetric(ev.author_and_researcher_matching?.author_entity_resolution?.cluster_recall)],
          ],
        },
        {
          title: "Recommendations (Co-Save CF vs Popularity)",
          rows: [
            ["Precision@5", fmtMetric(ev.recommendations?.baseline_popularity?.precision_at_5), fmtMetric(ev.recommendations?.personalized_cosave_cf?.precision_at_5)],
            ["Recall@5", fmtMetric(ev.recommendations?.baseline_popularity?.recall_at_5), fmtMetric(ev.recommendations?.personalized_cosave_cf?.recall_at_5)],
            ["NDCG@5", fmtMetric(ev.recommendations?.baseline_popularity?.ndcg_at_5), fmtMetric(ev.recommendations?.personalized_cosave_cf?.ndcg_at_5)],
          ],
        },
        {
          title: "Trend Spike & Spam Anomaly Detection",
          rows: [
            ["Trend Precision", "—", fmtMetric(ev.trends_and_spam?.trend_spike_detection?.precision)],
            ["Trend Recall / FPR", "—", `${fmtMetric(ev.trends_and_spam?.trend_spike_detection?.recall)} / ${fmtMetric(ev.trends_and_spam?.trend_spike_detection?.false_positive_rate)}`],
            ["Spam Precision", "—", fmtMetric(ev.trends_and_spam?.spam_detection?.precision)],
            ["Spam Recall / F1", "—", `${fmtMetric(ev.trends_and_spam?.spam_detection?.recall)} / ${fmtMetric(ev.trends_and_spam?.spam_detection?.f1)}`],
          ],
        },
        {
          title: "PDF Research Assistant (RAG)",
          rows: [
            ["Retrieval Recall@5", "—", fmtMetric(ev.pdf_assistant?.retrieval_recall_at_5)],
            ["Citation Verification", "—", ev.pdf_assistant?.citation_integrity_verified === true ? "100.0% (Verified)" : "Not evaluated"],
            ["Intent Routing Accuracy", "—", fmtMetric(ev.pdf_assistant?.intent_classification_accuracy)],
            ["Answer Correctness", "—", fmtMetric(ev.pdf_assistant?.answer_correctness)],
            ["Grounding Quality", "—", fmtMetric(ev.pdf_assistant?.grounding_quality)],
          ],
        },
      ]
    : [];

  const chartCompare = ev
    ? [
        { metric: "Search NDCG@5 (Hybrid vs KW)", improved: Number(ev.search?.hybrid_with_pagerank?.ndcg_at_5 || 0) * 100, baseline: Number(ev.search?.baseline_keyword?.ndcg_at_5 || 0) * 100 },
        { metric: "Dedup F1 (LSH vs Exact)", improved: Number(ev.deduplication?.minhash_lsh_plus_identifiers?.f1 || 0) * 100, baseline: Number(ev.deduplication?.baseline_exact_match?.f1 || 0) * 100 },
        { metric: "Matcher P@5 (Affinity vs Pop)", improved: Number(ev.author_and_researcher_matching?.researcher_matching?.affinity_matching?.precision_at_5 || 0) * 100, baseline: Number(ev.author_and_researcher_matching?.researcher_matching?.baseline_popularity?.precision_at_5 || 0) * 100 },
        { metric: "Recs NDCG@5 (CF vs Pop)", improved: Number(ev.recommendations?.personalized_cosave_cf?.ndcg_at_5 || 0) * 100, baseline: Number(ev.recommendations?.baseline_popularity?.ndcg_at_5 || 0) * 100 },
        { metric: "Spam F1", improved: Number(ev.trends_and_spam?.spam_detection?.f1 || 0) * 100, baseline: 0 },
      ]
    : [];

  return (
    <div style={{ display: "grid", gap: 18 }}>
      <div className="admin-card">
        <div className="admin-card-head">
          <div>
            <h3>Quantitative Evaluation &amp; Baselines</h3>
            <p className="page-sub" style={{ fontSize: 12.5, marginTop: 2 }}>
              {ev?.evaluated_at
                ? `Latest evaluation: ${String(ev.evaluated_at).slice(0, 19).replace("T", " ")} UTC · Corpus: ${ev.dataset?.seed_papers ?? "—"} papers, ${ev.dataset?.members ?? "—"} members, ${ev.dataset?.activity_events ?? "—"} events`
                : "No evaluation report generated yet. Any unmeasured metric reports “Not evaluated”."}
            </p>
          </div>
          <button type="button" className="btn-primary" disabled={running} onClick={handleRunBenchmarks}>
            {running ? "Running Full Evaluation..." : "Run Evaluation Suite"}
          </button>
        </div>

        {loading && !ev ? (
          <p className="page-sub">Loading evaluation reports...</p>
        ) : !ev ? (
          <p className="page-sub">Not evaluated yet. Click “Run Evaluation Suite” to generate real metrics.</p>
        ) : (
          <>
            <AdminBarChart
              data={chartCompare}
              labelKey="metric"
              valueKey="improved"
              secondaryKey="baseline"
              color="var(--teal)"
              secondaryColor="var(--text-muted)"
              valueFormatter={(v) => `${Number(v).toFixed(1)}%`}
            />
            <div className="page-sub" style={{ fontSize: 11.5, marginTop: 6 }}>
              Teal bar = Upgraded System · Parentheses = Baseline Score
            </div>
          </>
        )}
      </div>

      {cards.length > 0 && (
        <div className="admin-grid-2">
          {cards.map((c) => (
            <div key={c.title} className="admin-card">
              <div className="admin-card-head" style={{ marginBottom: 10 }}>
                <h3>{c.title}</h3>
              </div>
              <table className="admin-table">
                <thead>
                  <tr>
                    <th>Metric</th>
                    <th>Baseline</th>
                    <th>System Result</th>
                  </tr>
                </thead>
                <tbody>
                  {c.rows.map(([mLabel, baseVal, sysVal]) => (
                    <tr key={mLabel}>
                      <td>{mLabel}</td>
                      <td className="page-sub">{baseVal}</td>
                      <td style={{ fontWeight: 700, color: sysVal === "Not evaluated" ? "var(--text-soft)" : "var(--gold)" }}>
                        {sysVal}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ))}
        </div>
      )}

      {ev?.limitations?.length > 0 && (
        <div className="admin-card">
          <div className="admin-card-head" style={{ marginBottom: 8 }}>
            <h3>Recorded Methodological Notes &amp; Limitations</h3>
          </div>
          <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13, color: "var(--text-muted)", lineHeight: 1.6 }}>
            {ev.limitations.map((lim, i) => <li key={i}>{lim}</li>)}
          </ul>
        </div>
      )}

      <div className="admin-card">
        <div className="admin-card-head">
          <h3>Evaluation Run History ({history.length})</h3>
        </div>
        {history.length === 0 ? (
          <p className="page-sub">No database benchmark runs logged yet — click “Run Evaluation Suite” to record a snapshot.</p>
        ) : (
          <table className="admin-table">
            <thead>
              <tr>
                <th>Run #</th>
                <th>Evaluated At</th>
                <th>Triggered By</th>
                <th>Search Hybrid NDCG@5</th>
                <th>Dedup F1</th>
                <th>Spam F1</th>
              </tr>
            </thead>
            <tbody>
              {history.map((h) => (
                <tr key={h.id}>
                  <td>#{h.id}</td>
                  <td>{formatRelativeDate(h.evaluated_at)}</td>
                  <td>{h.run_by_name}</td>
                  <td>{fmtMetric(h.results?.search?.hybrid_with_pagerank?.ndcg_at_5)}</td>
                  <td>{fmtMetric(h.results?.deduplication?.minhash_lsh_plus_identifiers?.f1)}</td>
                  <td>{fmtMetric(h.results?.trends_and_spam?.spam_detection?.f1)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
