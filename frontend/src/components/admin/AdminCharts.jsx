import React, { useMemo, useState } from "react";

const PALETTE = [
  "#e2b33b",
  "#34d399",
  "#60a5fa",
  "#f472b6",
  "#a78bfa",
  "#fb923c",
  "#2dd4bf",
  "#f87171",
];

export function AdminBarChart({
  data = [],
  labelKey = "label",
  valueKey = "value",
  secondaryKey = null,
  color = "var(--gold)",
  secondaryColor = "#60a5fa",
  height = 210,
  onSelect = null,
  selectedValue = null,
  valueFormatter = (v) => String(v ?? 0),
  emptyText = "No data in selected filter range.",
}) {
  if (!data || data.length === 0) {
    return <p className="page-sub" style={{ padding: "12px 0" }}>{emptyText}</p>;
  }
  const maxVal = Math.max(...data.map((d) => Number(d[valueKey] || 0)), 1);

  return (
    <div className="admin-barchart" style={{ minHeight: height }}>
      {data.map((item, idx) => {
        const lbl = String(item[labelKey] ?? "");
        const val = Number(item[valueKey] || 0);
        const secVal = secondaryKey ? Number(item[secondaryKey] || 0) : null;
        const pct = Math.max(2, Math.round((val / maxVal) * 100));
        const active = selectedValue && String(selectedValue) === lbl;
        return (
          <div
            key={`${lbl}-${idx}`}
            className={`admin-bar-row ${onSelect ? "clickable" : ""} ${active ? "active" : ""}`}
            onClick={() => onSelect?.(item)}
            role={onSelect ? "button" : undefined}
            tabIndex={onSelect ? 0 : undefined}
            onKeyDown={(e) => {
              if (onSelect && (e.key === "Enter" || e.key === " ")) {
                e.preventDefault();
                onSelect(item);
              }
            }}
          >
            <div className="admin-bar-label" title={lbl}>{lbl}</div>
            <div className="admin-bar-track">
              <div className="admin-bar-fill" style={{ width: `${pct}%`, background: color }} />
            </div>
            <div className="admin-bar-val">
              {valueFormatter(val)}
              {secVal !== null && (
                <span style={{ color: secondaryColor, marginLeft: 6, fontSize: 11 }}>
                  ({valueFormatter(secVal)})
                </span>
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}

export function AdminLineChart({
  data = [],
  xKey = "period",
  series = [],
  height = 220,
  emptyText = "No time-series points recorded for this selection.",
}) {
  const [hoverIdx, setHoverIdx] = useState(null);

  if (!data || data.length === 0 || !series || series.length === 0) {
    return <p className="page-sub" style={{ padding: "12px 0" }}>{emptyText}</p>;
  }

  const w = 640;
  const h = height;
  const padL = 42;
  const padR = 16;
  const padT = 18;
  const padB = 34;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;

  let maxVal = 1;
  data.forEach((pt) => {
    series.forEach((s) => {
      const v = Number(pt[s.key] || 0);
      if (v > maxVal) maxVal = v;
    });
  });

  const xPos = (i) => (data.length <= 1 ? padL + plotW / 2 : padL + (i / (data.length - 1)) * plotW);
  const yPos = (v) => padT + plotH - (Number(v || 0) / maxVal) * plotH;

  const yTicks = [0, 0.5, 1].map((t) => ({
    val: Math.round(maxVal * t),
    y: yPos(maxVal * t),
  }));

  const labelStep = Math.max(1, Math.ceil(data.length / 6));

  return (
    <div>
      <div className="admin-chart-legend">
        {series.map((s, idx) => (
          <span key={s.key} className="admin-legend-item">
            <span className="admin-legend-dot" style={{ background: s.color || PALETTE[idx % PALETTE.length] }} />
            {s.label || s.key}
          </span>
        ))}
      </div>
      <svg viewBox={`0 0 ${w} ${h}`} className="admin-svg-chart" role="img" aria-label="Trend line chart">
        {yTicks.map((tk) => (
          <g key={tk.val + "-" + tk.y}>
            <line x1={padL} x2={w - padR} y1={tk.y} y2={tk.y} stroke="rgba(255,255,255,0.08)" strokeDasharray="3 3" />
            <text x={padL - 6} y={tk.y + 4} textAnchor="end" fill="#71717a" fontSize="10.5">
              {tk.val}
            </text>
          </g>
        ))}

        {series.map((s, sIdx) => {
          const stroke = s.color || PALETTE[sIdx % PALETTE.length];
          const path = data
            .map((pt, i) => `${i === 0 ? "M" : "L"}${xPos(i).toFixed(1)},${yPos(pt[s.key]).toFixed(1)}`)
            .join(" ");
          return (
            <g key={s.key}>
              <path d={path} fill="none" stroke={stroke} strokeWidth="2.2" strokeLinejoin="round" />
              {data.map((pt, i) => (
                <circle
                  key={`${s.key}-${i}`}
                  cx={xPos(i)}
                  cy={yPos(pt[s.key])}
                  r={hoverIdx === i ? 4.5 : 2.6}
                  fill={stroke}
                  style={{ cursor: "pointer" }}
                  onMouseEnter={() => setHoverIdx(i)}
                  onMouseLeave={() => setHoverIdx(null)}
                />
              ))}
            </g>
          );
        })}

        {data.map((pt, i) =>
          i % labelStep === 0 || i === data.length - 1 ? (
            <text
              key={`lbl-${i}`}
              x={xPos(i)}
              y={h - 10}
              textAnchor="middle"
              fill="#a1a1aa"
              fontSize="10"
            >
              {String(pt[xKey] || "").slice(0, 10)}
            </text>
          ) : null
        )}
      </svg>
      {hoverIdx !== null && data[hoverIdx] && (
        <div className="admin-hover-readout">
          <strong>{data[hoverIdx][xKey]}</strong>
          {series.map((s) => (
            <span key={s.key} style={{ marginLeft: 10 }}>
              {s.label || s.key}: <strong>{data[hoverIdx][s.key] ?? 0}</strong>
            </span>
          ))}
        </div>
      )}
    </div>
  );
}

export function AdminDonutChart({
  data = [],
  labelKey = "label",
  valueKey = "value",
  size = 152,
  emptyText = "No distribution available.",
}) {
  if (!data || data.length === 0) {
    return <p className="page-sub" style={{ padding: "12px 0" }}>{emptyText}</p>;
  }
  const total = data.reduce((acc, d) => acc + Math.max(0, Number(d[valueKey] || 0)), 0);
  if (total === 0) {
    return <p className="page-sub" style={{ padding: "12px 0" }}>{emptyText}</p>;
  }

  const r = 52;
  const c = 2 * Math.PI * r;
  let acc = 0;

  return (
    <div className="admin-donut-wrap">
      <svg width={size} height={size} viewBox="0 0 140 140" className="admin-donut-svg">
        <circle cx="70" cy="70" r={r} fill="none" stroke="rgba(255,255,255,0.06)" strokeWidth="18" />
        {data.slice(0, 8).map((item, idx) => {
          const val = Math.max(0, Number(item[valueKey] || 0));
          const frac = val / total;
          const dash = frac * c;
          const offset = -acc * c;
          acc += frac;
          return (
            <circle
              key={`${item[labelKey]}-${idx}`}
              cx="70"
              cy="70"
              r={r}
              fill="none"
              stroke={PALETTE[idx % PALETTE.length]}
              strokeWidth="18"
              strokeDasharray={`${dash} ${c - dash}`}
              strokeDashoffset={offset}
              transform="rotate(-90 70 70)"
            />
          );
        })}
        <text x="70" y="67" textAnchor="middle" fill="#f4f4f5" fontSize="18" fontWeight="700">
          {total.toLocaleString()}
        </text>
        <text x="70" y="83" textAnchor="middle" fill="#71717a" fontSize="10">
          total
        </text>
      </svg>
      <div className="admin-donut-legend">
        {data.slice(0, 8).map((item, idx) => {
          const val = Number(item[valueKey] || 0);
          const pct = ((val / total) * 100).toFixed(1);
          return (
            <div key={`${item[labelKey]}-${idx}`} className="admin-donut-row">
              <span className="admin-legend-dot" style={{ background: PALETTE[idx % PALETTE.length] }} />
              <span className="admin-donut-lbl">{item[labelKey]}</span>
              <span className="admin-donut-num">{val} ({pct}%)</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function AdminHeatmap({ rows = [], fromKey = "from_dept", toKey = "to_dept", valueKey = "weight", emptyText = "No interaction matrix edges in filter range." }) {
  const { axes, map, maxVal } = useMemo(() => {
    const s = new Set();
    const m = new Map();
    let mx = 1;
    rows.forEach((r) => {
      const f = String(r[fromKey] || "");
      const t = String(r[toKey] || "");
      const v = Number(r[valueKey] || 0);
      if (f && t) {
        s.add(f);
        s.add(t);
        m.set(`${f}|${t}`, v);
        if (v > mx) mx = v;
      }
    });
    return { axes: Array.from(s).sort().slice(0, 10), map: m, maxVal: mx };
  }, [rows, fromKey, toKey, valueKey]);

  if (axes.length === 0) {
    return <p className="page-sub" style={{ padding: "12px 0" }}>{emptyText}</p>;
  }

  return (
    <div style={{ overflowX: "auto" }}>
      <table className="admin-heatmap-table">
        <thead>
          <tr>
            <th>From \ To</th>
            {axes.map((col) => (
              <th key={col}>{col}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {axes.map((rowAxis) => (
            <tr key={rowAxis}>
              <th>{rowAxis}</th>
              {axes.map((colAxis) => {
                const v = map.get(`${rowAxis}|${colAxis}`) || 0;
                const alpha = v > 0 ? 0.14 + 0.68 * (v / maxVal) : 0.03;
                return (
                  <td
                    key={`${rowAxis}-${colAxis}`}
                    title={`${rowAxis} -> ${colAxis}: ${v}`}
                    style={{
                      background: v > 0 ? `rgba(226, 179, 59, ${alpha.toFixed(2)})` : "rgba(255,255,255,0.02)",
                      color: alpha > 0.48 ? "#09090b" : "#e4e4e7",
                      fontWeight: v > 0 ? 700 : 400,
                    }}
                  >
                    {v > 0 ? v : "·"}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function InteractiveNetworkGraph({ nodes = [], edges = [], selectedNodeId = null, onSelectNode }) {
  const [zoom, setZoom] = useState(1);

  const layout = useMemo(() => {
    const w = 720;
    const h = 440;
    const cx = w / 2;
    const cy = h / 2;
    const depts = Array.from(new Set(nodes.map((n) => n.department || "GEN"))).sort();
    const deptIdxMap = new Map(depts.map((d, i) => [d, i]));
    const deptGroups = new Map();
    nodes.forEach((n) => {
      const d = n.department || "GEN";
      if (!deptGroups.has(d)) deptGroups.set(d, []);
      deptGroups.get(d).push(n);
    });

    const positioned = new Map();
    depts.forEach((d, dIdx) => {
      const group = deptGroups.get(d) || [];
      const sectorAngle = (dIdx / Math.max(1, depts.length)) * Math.PI * 2 - Math.PI / 2;
      const clusterCx = cx + Math.cos(sectorAngle) * 145;
      const clusterCy = cy + Math.sin(sectorAngle) * 118;
      group.forEach((n, idx) => {
        const subAngle = sectorAngle + ((idx - (group.length - 1) / 2) * 0.52);
        const subRadius = 26 + (idx % 3) * 28;
        positioned.set(n.id, {
          ...n,
          x: Math.max(36, Math.min(w - 36, clusterCx + Math.cos(subAngle) * subRadius)),
          y: Math.max(36, Math.min(h - 36, clusterCy + Math.sin(subAngle) * subRadius)),
          color: PALETTE[(deptIdxMap.get(d) || 0) % PALETTE.length],
        });
      });
    });
    return { w, h, positioned, depts };
  }, [nodes]);

  const connectedToSelected = useMemo(() => {
    if (!selectedNodeId) return null;
    const s = new Set([selectedNodeId]);
    edges.forEach((e) => {
      if (e.source === selectedNodeId) s.add(e.target);
      if (e.target === selectedNodeId) s.add(e.source);
    });
    return s;
  }, [edges, selectedNodeId]);

  if (nodes.length === 0) {
    return <p className="page-sub" style={{ padding: "18px 0" }}>No network nodes match the current filters.</p>;
  }

  return (
    <div className="admin-network-box">
      <div className="admin-network-toolbar">
        <div className="admin-chart-legend" style={{ marginBottom: 0 }}>
          <span className="admin-legend-item">
            <span className="admin-edge-sample solid" /> Real Research Collaborations
          </span>
          <span className="admin-legend-item">
            <span className="admin-edge-sample dashed" /> Social Ties (Follows / Friends / Groups)
          </span>
        </div>
        <div style={{ display: "flex", gap: 6 }}>
          <button type="button" className="btn-ghost" onClick={() => setZoom((z) => Math.max(0.75, +(z - 0.15).toFixed(2)))}>−</button>
          <button type="button" className="btn-ghost" onClick={() => setZoom(1)}>Reset</button>
          <button type="button" className="btn-ghost" onClick={() => setZoom((z) => Math.min(1.8, +(z + 0.15).toFixed(2)))}>+</button>
        </div>
      </div>
      <div className="admin-network-canvas">
        <svg
          viewBox={`0 0 ${layout.w} ${layout.h}`}
          style={{ width: "100%", height: "auto", transform: `scale(${zoom})`, transformOrigin: "center center", transition: "transform 0.15s ease" }}
          role="img"
          aria-label="Institutional Research Collaboration Network"
        >
          {edges.map((e, idx) => {
            const src = layout.positioned.get(e.source);
            const dst = layout.positioned.get(e.target);
            if (!src || !dst) return null;
            const highlighted =
              !selectedNodeId || e.source === selectedNodeId || e.target === selectedNodeId;
            const isCollab = e.category === "collaboration";
            return (
              <line
                key={`${e.source}-${e.target}-${e.collaboration_type}-${idx}`}
                x1={src.x}
                y1={src.y}
                x2={dst.x}
                y2={dst.y}
                stroke={isCollab ? (e.cross_department ? "#e2b33b" : "#34d399") : "#64748b"}
                strokeOpacity={highlighted ? (isCollab ? 0.72 : 0.4) : 0.08}
                strokeWidth={isCollab ? Math.min(3.2, 1 + Math.log1p(e.weight)) : 1.1}
                strokeDasharray={isCollab ? undefined : "4 3"}
              >
                <title>{`${src.name} ↔ ${dst.name} · ${e.collaboration_type} (${e.label})`}</title>
              </line>
            );
          })}

          {Array.from(layout.positioned.values()).map((n) => {
            const active = selectedNodeId === n.id;
            const dimmed = connectedToSelected && !connectedToSelected.has(n.id);
            const radius = Math.min(14, 5.5 + Math.sqrt(Math.max(0, n.degree || 0)) * 1.6);
            return (
              <g
                key={n.id}
                transform={`translate(${n.x}, ${n.y})`}
                style={{ cursor: "pointer", opacity: dimmed ? 0.25 : 1 }}
                onClick={() => onSelectNode?.(active ? null : n.id)}
              >
                <circle
                  r={active ? radius + 3 : radius}
                  fill={n.color}
                  stroke={active ? "#ffffff" : "#09090b"}
                  strokeWidth={active ? 2.4 : 1.4}
                >
                  <title>{`${n.name} (${n.department} · ${n.role}) — ${n.degree} links`}</title>
                </circle>
                {(active || n.degree >= 6 || layout.positioned.size <= 24) && (
                  <text
                    y={radius + 11}
                    textAnchor="middle"
                    fill="#d4d4d8"
                    fontSize="9.2"
                    fontWeight={active ? "700" : "500"}
                  >
                    {String(n.name || "").split(" ").slice(0, 2).join(" ")}
                  </text>
                )}
              </g>
            );
          })}
        </svg>
      </div>
    </div>
  );
}
