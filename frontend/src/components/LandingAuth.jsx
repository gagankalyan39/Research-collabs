import React, { useEffect, useState } from "react";
import { apiGet, apiPost } from "../api";
import xyzLogo from "../assets/xyz-university-logo.png";
import xyzCrest from "../assets/xyz-university-crest.png";

const DEPARTMENTS = [
  { code: "CSE", label: "CSE — Computer Science & AI", papers: 77 },
  { code: "CYB", label: "CYB — Cybersecurity & Systems", papers: 76 },
  { code: "ECE", label: "ECE — Electronics, Edge & IoT", papers: 76 },
  { code: "BIO", label: "BIO — Bioinformatics & Biotech", papers: 74 },
  { code: "ROB", label: "ROB — Robotics & Autonomous", papers: 74 },
  { code: "DMW", label: "DMW — Data Mining & Warehousing", papers: 72 },
  { code: "PHY", label: "PHY — Physics & Applied Math", papers: 67 },
  { code: "ECO", label: "ECO — FinTech & Economics", papers: 57 },
];

export function LandingAuth({
  authStatus,
  health,
  commonsStats,
  session,
  onSignedIn,
  onOpenWorkspace,
}) {
  const [modalOpen, setModalOpen] = useState(
    () => typeof window !== "undefined" && window.location.pathname === "/login"
  );
  const [tab, setTab] = useState("signin");
  const [errorMsg, setErrorMsg] = useState("");
  const [busy, setBusy] = useState(false);

  const [loginEmail, setLoginEmail] = useState("");
  const [loginPwd, setLoginPwd] = useState("");

  const [regEmail, setRegEmail] = useState("");
  const [regName, setRegName] = useState("");
  const [regUnivId, setRegUnivId] = useState("");
  const [regDept, setRegDept] = useState("CSE");
  const [regRole, setRegRole] = useState("student");
  const [regBatch, setRegBatch] = useState("");
  const [regPwd, setRegPwd] = useState("");
  const [regPwd2, setRegPwd2] = useState("");
  const [editedFields, setEditedFields] = useState(() => new Set());

  const requiredDomain = authStatus?.required_domain || "xyzuniversity.edu.in";

  useEffect(() => {
    const clean = regEmail.trim().toLowerCase();
    if (!clean.includes("@")) return undefined;
    const timer = setTimeout(async () => {
      try {
        const parsed = await apiGet(`/auth/parse-email?email=${encodeURIComponent(clean)}`);
        if (!editedFields.has("name")) setRegName(parsed.full_name || "");
        if (!editedFields.has("uid")) setRegUnivId(parsed.university_id || "");
        if (!editedFields.has("dept") && parsed.department) setRegDept(parsed.department);
        if (!editedFields.has("role") && parsed.role) setRegRole(parsed.role);
        if (!editedFields.has("batch")) setRegBatch(parsed.batch_year ? String(parsed.batch_year) : "");
      } catch {
        // Ignore partial typing
      }
    }, 180);
    return () => clearTimeout(timer);
  }, [regEmail, editedFields]);

  const markEdited = (field) => {
    setEditedFields((prev) => new Set(prev).add(field));
  };

  const openModal = (preferred = "signin") => {
    setTab(preferred);
    setErrorMsg("");
    setModalOpen(true);
  };

  const validateDomain = (email) => {
    const clean = email.trim().toLowerCase();
    if (!clean.endsWith(`@${requiredDomain}`) || clean.indexOf("@") <= 0) {
      throw new Error(`Please use your official @${requiredDomain} email address.`);
    }
    return clean;
  };

  const handleLogin = async (e) => {
    e.preventDefault();
    setErrorMsg("");
    setBusy(true);
    try {
      const email = validateDomain(loginEmail);
      const res = await apiPost("/auth/login", { email, password: loginPwd });
      onSignedIn({ access_token: res.access_token, profile: res.profile });
      setModalOpen(false);
    } catch (err) {
      setErrorMsg(err.message);
    } finally {
      setBusy(false);
    }
  };

  const handleRegister = async (e) => {
    e.preventDefault();
    setErrorMsg("");
    if (regPwd !== regPwd2) {
      setErrorMsg("Passwords do not match.");
      return;
    }
    setBusy(true);
    try {
      const email = validateDomain(regEmail);
      const res = await apiPost("/auth/register", {
        email,
        password: regPwd,
        full_name: regName.trim() || null,
        university_id: regUnivId.trim() || null,
        department: regDept,
        role: regRole,
        batch_year: regBatch.trim() ? Number(regBatch.trim()) : null,
      });
      onSignedIn({ access_token: res.access_token, profile: res.profile });
      setModalOpen(false);
    } catch (err) {
      setErrorMsg(err.message);
    } finally {
      setBusy(false);
    }
  };

  const papersCount = commonsStats?.papers ?? health?.papers ?? 573;
  const passagesCount = commonsStats?.passages ?? health?.passages ?? 33685;
  const membersCount = commonsStats?.university_members ?? 92;
  const activeModel = health?.llm?.active_model || "LM Studio · qwen3.5-4b";

  return (
    <div className="landing-wrap">
      <header className="oa-nav">
        <div className="oa-nav-inner">
          <a href="#top" className="oa-logo">
            <img src={xyzCrest} alt="XYZ University Seal" className="brand-crest-sm" />
            <span>Research Commons for XYZ University</span>
          </a>
          <nav className="oa-links">
            <a href="#corpus">Corpus</a>
            <a href="#departments">Departments</a>
            <a href="#platform">Capabilities</a>
          </nav>
          <div className="oa-nav-actions">
            {session?.profile ? (
              <button type="button" className="pill-light" onClick={onOpenWorkspace}>
                Open Platform ↗
              </button>
            ) : (
              <>
                <button type="button" className="pill-dark" onClick={() => openModal("signin")}>
                  Sign In
                </button>
                <button type="button" className="pill-light" onClick={() => openModal("register")}>
                  Join Commons ↗
                </button>
              </>
            )}
          </div>
        </div>
      </header>

      <main id="top">
        <section className="oa-hero">
          <div className="hero-emblem-plaque">
            <img src={xyzLogo} alt="XYZ University Official Crest" />
          </div>
          <div className="oa-kicker-row" style={{ display: "flex", justifyContent: "center" }}>
            <span>XYZ University · Local PostgreSQL + pgvector + LM Studio</span>
          </div>
          <h1>Research Commons for XYZ University</h1>
          <p className="oa-hero-sub">
            A personalized academic collaboration feed, peer-reviewed PDF library, and verified
            RAG research assistant running natively on your campus database and local LLM.
          </p>
          <div className="oa-hero-ctas">
            {session?.profile ? (
              <button type="button" className="pill-light" onClick={onOpenWorkspace}>
                Enter Research Workspace ↗
              </button>
            ) : (
              <>
                <button type="button" className="pill-light" onClick={() => openModal("register")}>
                  Create @{requiredDomain} Account ↗
                </button>
                <button type="button" className="pill-dark" onClick={() => openModal("signin")}>
                  Sign In to Account
                </button>
              </>
            )}
          </div>
        </section>

        <section id="corpus" className="oa-stats">
          <div className="oa-stat-card">
            <div className="oa-stat-val">{Number(papersCount).toLocaleString()}</div>
            <div className="oa-stat-lbl">Indexed PDF Research Papers</div>
          </div>
          <div className="oa-stat-card">
            <div className="oa-stat-val">{Number(passagesCount).toLocaleString()}</div>
            <div className="oa-stat-lbl">pgvector 384-d Passages + FTS</div>
          </div>
          <div className="oa-stat-card">
            <div className="oa-stat-val">{Number(membersCount).toLocaleString()}+</div>
            <div className="oa-stat-lbl">University Researchers &amp; Threads</div>
          </div>
          <div className="oa-stat-card">
            <div className="oa-stat-val" style={{ fontSize: 19 }}>{activeModel}</div>
            <div className="oa-stat-lbl">Local AI Provider ({health?.llm?.configured_provider || "lm_studio"})</div>
          </div>
        </section>

        <section id="departments" className="oa-section">
          <h2>Academic Schools &amp; Research Domains</h2>
          <div className="oa-dept-grid">
            {DEPARTMENTS.map((d) => (
              <div key={d.code} className="oa-dept-card">
                <div className="oa-dept-code">
                  {d.code} · {d.papers} papers
                </div>
                <h4 style={{ margin: "6px 0 4px" }}>{d.label.split("—")[1]?.trim()}</h4>
              </div>
            ))}
          </div>
        </section>

        <section id="platform" className="oa-section">
          <h2>Core Research Platform Capabilities</h2>
          <div className="oa-dept-grid">
            <div className="oa-dept-card">
              <h4 style={{ marginTop: 0 }}>Personalized Research Feed</h4>
              <p className="page-sub">
                16 selectable research interests, behavioral learning, For You / Following / Trending /
                Saved / Not Interested tabs, and strict per-user isolation.
              </p>
            </div>
            <div className="oa-dept-card">
              <h4 style={{ marginTop: 0 }}>Private &amp; Shared PDF Library</h4>
              <p className="page-sub">
                Page-preserving PyMuPDF + Tesseract OCR extraction, embedded PDF viewer, page inspection,
                colleague sharing, and access-controlled retrieval.
              </p>
            </div>
            <div className="oa-dept-card">
              <h4 style={{ marginTop: 0 }}>Intent-Routed AI Assistant</h4>
              <p className="page-sub">
                Answers greetings and general AI/ML questions directly while grounding PDF questions,
                term lookups, and page analysis in real verified [S#] citations.
              </p>
            </div>
          </div>
        </section>
      </main>

      {modalOpen && (
        <div className="modal-backdrop" onClick={(e) => e.target === e.currentTarget && setModalOpen(false)}>
          <div className="modal-panel">
            <div className="modal-head">
              <div className="auth-emblem-chip">
                <img src={xyzCrest} alt="XYZ University Crest" className="brand-crest-md" />
                <h2>{tab === "signin" ? "Sign In" : "Create University Account"}</h2>
              </div>
              <button type="button" className="btn-ghost" onClick={() => setModalOpen(false)}>
                ✕
              </button>
            </div>

            <div className="tabs-row">
              <button
                type="button"
                className={`tab-chip ${tab === "signin" ? "active" : ""}`}
                onClick={() => openModal("signin")}
              >
                Sign In
              </button>
              <button
                type="button"
                className={`tab-chip ${tab === "register" ? "active" : ""}`}
                onClick={() => openModal("register")}
              >
                Register
              </button>
            </div>

            {tab === "signin" ? (
              <form onSubmit={handleLogin}>
                <label className="field-label" htmlFor="loginEmail">
                  University Email
                </label>
                <input
                  id="loginEmail"
                  type="email"
                  className="input"
                  placeholder={`name@${requiredDomain}`}
                  value={loginEmail}
                  onChange={(e) => setLoginEmail(e.target.value)}
                  required
                />
                <label className="field-label" htmlFor="loginPwd">
                  Password
                </label>
                <input
                  id="loginPwd"
                  type="password"
                  className="input"
                  placeholder="Enter your password"
                  value={loginPwd}
                  onChange={(e) => setLoginPwd(e.target.value)}
                  required
                />
                {errorMsg && <div className="alert alert-error">{errorMsg}</div>}
                <button
                  type="submit"
                  className="btn-primary"
                  style={{ width: "100%", marginTop: 14 }}
                  disabled={busy}
                >
                  {busy ? "Signing in..." : "Sign In"}
                </button>
              </form>
            ) : (
              <form onSubmit={handleRegister}>
                <label className="field-label" htmlFor="regEmail">
                  Institutional Email (@{requiredDomain})
                </label>
                <input
                  id="regEmail"
                  type="email"
                  className="input"
                  placeholder={`hello.eai24@${requiredDomain}`}
                  value={regEmail}
                  onChange={(e) => setRegEmail(e.target.value)}
                  required
                />

                <div className="form-grid-2">
                  <div>
                    <label className="field-label" htmlFor="regName">
                      Full Name
                    </label>
                    <input
                      id="regName"
                      type="text"
                      className="input"
                      value={regName}
                      onChange={(e) => {
                        markEdited("name");
                        setRegName(e.target.value);
                      }}
                      required
                    />
                  </div>
                  <div>
                    <label className="field-label" htmlFor="regUnivId">
                      University ID
                    </label>
                    <input
                      id="regUnivId"
                      type="text"
                      className="input"
                      value={regUnivId}
                      onChange={(e) => {
                        markEdited("uid");
                        setRegUnivId(e.target.value);
                      }}
                    />
                  </div>
                  <div>
                    <label className="field-label" htmlFor="regDept">
                      Department
                    </label>
                    <select
                      id="regDept"
                      className="select"
                      value={regDept}
                      onChange={(e) => {
                        markEdited("dept");
                        setRegDept(e.target.value);
                      }}
                    >
                      {DEPARTMENTS.map((d) => (
                        <option key={d.code} value={d.code}>
                          {d.label}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className="field-label" htmlFor="regRole">
                      Role
                    </label>
                    <select
                      id="regRole"
                      className="select"
                      value={regRole}
                      onChange={(e) => {
                        markEdited("role");
                        setRegRole(e.target.value);
                      }}
                    >
                      <option value="student">Student</option>
                      <option value="researcher">Researcher</option>
                      <option value="faculty">Faculty</option>
                      <option value="admin">Admin</option>
                    </select>
                  </div>
                </div>

                <label className="field-label" htmlFor="regBatch">
                  Batch / Cohort Year
                </label>
                <input
                  id="regBatch"
                  type="number"
                  min="1990"
                  max="2040"
                  className="input"
                  value={regBatch}
                  onChange={(e) => {
                    markEdited("batch");
                    setRegBatch(e.target.value);
                  }}
                />

                <div className="form-grid-2">
                  <div>
                    <label className="field-label" htmlFor="regPwd">
                      Password
                    </label>
                    <input
                      id="regPwd"
                      type="password"
                      minLength={6}
                      className="input"
                      value={regPwd}
                      onChange={(e) => setRegPwd(e.target.value)}
                      required
                    />
                  </div>
                  <div>
                    <label className="field-label" htmlFor="regPwd2">
                      Confirm Password
                    </label>
                    <input
                      id="regPwd2"
                      type="password"
                      minLength={6}
                      className="input"
                      value={regPwd2}
                      onChange={(e) => setRegPwd2(e.target.value)}
                      required
                    />
                  </div>
                </div>

                {errorMsg && <div className="alert alert-error">{errorMsg}</div>}
                <button
                  type="submit"
                  className="btn-primary"
                  style={{ width: "100%", marginTop: 14 }}
                  disabled={busy}
                >
                  {busy ? "Creating Account..." : "Create Account & Continue"}
                </button>
              </form>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
