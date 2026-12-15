import React, { useEffect, useState } from "react";
import { apiGet, apiPost } from "../api";
import xyzCrest from "../assets/xyz-university-crest.png";

export function OnboardingModal({ onCompleted }) {
  const [interests, setInterests] = useState([]);
  const [selectedIds, setSelectedIds] = useState(new Set());
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    apiGet("/interests")
      .then((rows) => setInterests(Array.isArray(rows) ? rows : []))
      .catch((err) => setError(err.message))
      .finally(() => setLoading(false));
  }, []);

  const toggle = (id) => {
    setError("");
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const handleContinue = async () => {
    if (selectedIds.size === 0) {
      setError("Please choose at least one research interest to personalize your feed.");
      return;
    }
    setSaving(true);
    setError("");
    try {
      const result = await apiPost("/users/me/interests", {
        interest_ids: Array.from(selectedIds),
      });
      onCompleted(result);
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="modal-backdrop">
      <div className="modal-panel modal-panel-wide">
        <div className="modal-head">
          <div className="auth-emblem-chip">
            <img src={xyzCrest} alt="XYZ University Crest" className="brand-crest-md" />
            <div>
              <h2>Choose your research interests</h2>
              <p className="page-sub">
                Select at least one area so Research Commons for XYZ University can build your personalized feed and researcher suggestions.
              </p>
            </div>
          </div>
          <span className="tag-pill">{selectedIds.size} selected</span>
        </div>

        {loading ? (
          <p className="page-sub">Loading research topics...</p>
        ) : (
          <div className="interests-grid">
            {interests.map((item) => {
              const active = selectedIds.has(item.id);
              return (
                <button
                  key={item.id}
                  type="button"
                  className={`interest-card ${active ? "selected" : ""}`}
                  onClick={() => toggle(item.id)}
                >
                  <div className="interest-card-title">
                    <span>{item.name}</span>
                    <span>{active ? "✓" : "+"}</span>
                  </div>
                  <div className="interest-card-desc">{item.description}</div>
                </button>
              );
            })}
          </div>
        )}

        {error && <div className="alert alert-error">{error}</div>}

        <div style={{ display: "flex", justifyContent: "flex-end", gap: 10, marginTop: 12 }}>
          <button
            type="button"
            className="btn-primary"
            onClick={handleContinue}
            disabled={saving || selectedIds.size === 0}
          >
            {saving ? "Saving Preferences..." : "Continue to My Research Feed →"}
          </button>
        </div>
      </div>
    </div>
  );
}
