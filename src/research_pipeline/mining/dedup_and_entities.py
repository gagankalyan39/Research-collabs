"""Record deduplication (DOI/arXiv/Title/MinHash+LSH) and Author Entity Resolution (F5)."""

from __future__ import annotations

from collections import defaultdict
from difflib import SequenceMatcher
import hashlib
import re
from typing import Any, Iterable

from datasketch import MinHash, MinHashLSH
from psycopg.types.json import Jsonb

_PUNCT_RE = re.compile(r"[^a-z0-9\s]+")
_WS_RE = re.compile(r"\s+")
_PREPRINT_SUFFIX_RE = re.compile(r"\s*(?:\[(?:preprint|v\d+|arxiv)\]|v\d+)$", re.IGNORECASE)
_FIRST_NAME_MIN_LEN = 3


def normalize_doi(raw: str | None) -> str | None:
    if not raw:
        return None
    s = str(raw).strip().lower()
    s = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", s)
    return s or None


def normalize_arxiv_id(raw: str | None) -> str | None:
    if not raw:
        return None
    s = str(raw).strip().lower()
    s = re.sub(r"^https?://arxiv\.org/(?:abs|pdf)/", "", s)
    s = s.removesuffix(".pdf")
    s = re.sub(r"v\d+$", "", s)
    return s or None


def normalize_title(raw: str | None) -> str:
    if not raw:
        return ""
    text = str(raw).strip().lower()
    text = _PREPRINT_SUFFIX_RE.sub("", text).strip()
    text = _PUNCT_RE.sub(" ", text)
    return _WS_RE.sub(" ", text).strip()


def _shingles(text: str, k: int = 4) -> set[str]:
    cleaned = normalize_title(text)
    if len(cleaned) <= k:
        return {cleaned} if cleaned else set()
    tokens = cleaned.split()
    char_s = {cleaned[i : i + k] for i in range(len(cleaned) - k + 1)}
    word_s = {" ".join(tokens[i : i + 2]) for i in range(max(0, len(tokens) - 1))}
    return char_s | word_s


def compute_minhash(text: str, *, num_perm: int = 128) -> MinHash:
    mh = MinHash(num_perm=num_perm)
    for sh in _shingles(text):
        mh.update(sh.encode("utf-8"))
    return mh


def _titles_compatible(t1: str, t2: str) -> bool:
    """Verify two titles match closely enough (handling subtitle drops & minor wording edits)."""
    n1, n2 = normalize_title(t1), normalize_title(t2)
    if not n1 or not n2:
        return False
    if n1 == n2:
        return True
    short, long = (n1, n2) if len(n1) <= len(n2) else (n2, n1)
    # Catch subtitle-stripped variant: "Title: A Survey" -> "Title"
    if len(short) >= 18 and long.startswith(short + " "):
        return True
    toks1, toks2 = set(n1.split()), set(n2.split())
    jacc = len(toks1 & toks2) / max(1, len(toks1 | toks2))
    seq = SequenceMatcher(None, n1, n2).ratio()
    return (jacc >= 0.72 and seq >= 0.75) or seq >= 0.86


def _authors_overlap(a1: list[str], a2: list[str]) -> bool:
    if not a1 or not a2:
        return True
    lasts1 = {parse_author_name(a)["last"] for a in a1 if a}
    lasts2 = {parse_author_name(a)["last"] for a in a2 if a}
    return bool(lasts1 & lasts2)


class _UnionFind:
    def __init__(self, items: Iterable[str]) -> None:
        self.parent = {x: x for x in items}

    def find(self, x: str) -> str:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: str, b: str) -> bool:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return False
        if ra < rb:
            self.parent[rb] = ra
        else:
            self.parent[ra] = rb
        return True


def deduplicate_catalog_records(
    records: list[dict[str, Any]],
    *,
    lsh_threshold: float = 0.55,
    num_perm: int = 128,
) -> tuple[list[dict[str, Any]], dict[str, tuple[str, str]], list[tuple[str, str, str]]]:
    """Deduplicate multi-source scholarly records via DOI, arXiv ID, normalized title & MinHash+LSH.

    Returns `(clusters, record_link_map, predicted_pairs)` where:
    - `clusters`: list of merged cluster dicts (`cluster_id`, `canonical_title`, `sources`, `member_record_ids`, ...)
    - `record_link_map`: `{record_id: (cluster_id, match_method)}`
    - `predicted_pairs`: list of `(rec_id_1, rec_id_2, method)` pairs linked within clusters
    """
    if not records:
        return [], {}, []

    by_id = {str(r["record_id"]): r for r in records}
    uf = _UnionFind(by_id.keys())
    pair_reasons: dict[tuple[str, str], str] = {}

    def _link(a: str, b: str, method: str) -> None:
        if a == b:
            return
        pair = (a, b) if a < b else (b, a)
        pair_reasons.setdefault(pair, method)
        uf.union(a, b)

    # 1. Exact identifier matching: DOI, arXiv ID, OpenAlex ID
    doi_buckets: dict[str, list[str]] = defaultdict(list)
    arxiv_buckets: dict[str, list[str]] = defaultdict(list)
    oa_buckets: dict[str, list[str]] = defaultdict(list)
    title_buckets: dict[str, list[str]] = defaultdict(list)

    for r in records:
        rid = str(r["record_id"])
        doi = normalize_doi(r.get("doi"))
        if doi:
            doi_buckets[doi].append(rid)
        ax = normalize_arxiv_id(r.get("arxiv_id"))
        if ax:
            arxiv_buckets[ax].append(rid)
        oa = str(r.get("openalex_id") or "").strip().lower()
        if oa:
            oa_buckets[oa].append(rid)
        nt = normalize_title(r.get("title"))
        if len(nt) >= 8:
            title_buckets[nt].append(rid)

    for bucket, method in (
        (doi_buckets, "doi"),
        (arxiv_buckets, "arxiv_id"),
        (oa_buckets, "openalex_id"),
        (title_buckets, "normalized_title"),
    ):
        for rids in bucket.values():
            if len(rids) > 1:
                head = rids[0]
                for other in rids[1:]:
                    _link(head, other, method)

    # 2. MinHash + LSH over title + leading abstract shingles
    lsh = MinHashLSH(threshold=lsh_threshold, num_perm=num_perm)
    minhashes: dict[str, MinHash] = {}
    for r in records:
        rid = str(r["record_id"])
        mh = compute_minhash(str(r.get("title") or ""), num_perm=num_perm)
        minhashes[rid] = mh
        try:
            lsh.insert(rid, mh)
        except ValueError:
            pass

    for rid, mh in minhashes.items():
        candidates = lsh.query(mh)
        if len(candidates) <= 1:
            continue
        rec_a = by_id[rid]
        for cand_id in candidates:
            if cand_id <= rid:
                continue
            rec_b = by_id[cand_id]
            if _titles_compatible(str(rec_a.get("title") or ""), str(rec_b.get("title") or "")) and _authors_overlap(
                list(rec_a.get("authors") or []),
                list(rec_b.get("authors") or []),
            ):
                _link(rid, cand_id, "minhash_lsh")

    # Group into canonical clusters preserving all sources
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rid, rec in by_id.items():
        groups[uf.find(rid)].append(rec)

    clusters: list[dict[str, Any]] = []
    record_link_map: dict[str, tuple[str, str]] = {}

    for root_id, members in groups.items():
        # Prefer local university_library / longer canonical title / OpenAlex DOI holder
        members.sort(
            key=lambda m: (
                0 if m.get("source") == "university_library" else 1,
                0 if m.get("doi") else 1,
                -len(str(m.get("title") or "")),
                str(m["record_id"]),
            )
        )
        canon = members[0]
        sources: list[str] = []
        for m in members:
            src = str(m.get("source") or "external")
            if src not in sources:
                sources.append(src)
        member_ids = [str(m["record_id"]) for m in members]
        methods_used: list[str] = []
        for a in member_ids:
            for b in member_ids:
                if a < b and (a, b) in pair_reasons:
                    mname = pair_reasons[(a, b)]
                    if mname not in methods_used:
                        methods_used.append(mname)

        cid = "clu_" + hashlib.sha1("|".join(sorted(member_ids)).encode("utf-8")).hexdigest()[:12]
        canon_paper_id = next((int(m["paper_id"]) for m in members if m.get("paper_id") is not None), None)
        best_doi = next((normalize_doi(m.get("doi")) for m in members if normalize_doi(m.get("doi"))), None)
        best_ax = next((normalize_arxiv_id(m.get("arxiv_id")) for m in members if normalize_arxiv_id(m.get("arxiv_id"))), None)
        best_oa = next((str(m["openalex_id"]) for m in members if m.get("openalex_id")), None)

        clusters.append(
            {
                "cluster_id": cid,
                "canonical_title": str(canon.get("title") or ""),
                "canonical_doi": best_doi,
                "canonical_arxiv_id": best_ax,
                "canonical_openalex_id": best_oa,
                "canonical_paper_id": canon_paper_id,
                "sources": sources,
                "member_record_ids": member_ids,
                "match_reasons": methods_used or ["singleton"],
                "similarity_score": 1.0 if len(members) == 1 else 0.96,
            }
        )
        for m in members:
            rid = str(m["record_id"])
            m_method = next(
                (
                    pair_reasons[(min(rid, o), max(rid, o))]
                    for o in member_ids
                    if o != rid and (min(rid, o), max(rid, o)) in pair_reasons
                ),
                "canonical",
            )
            record_link_map[rid] = (cid, m_method)

    predicted_pairs = [(a, b, meth) for (a, b), meth in sorted(pair_reasons.items())]
    return clusters, record_link_map, predicted_pairs


# ── Author Entity Resolution ─────────────────────────────────────────────────


def parse_author_name(raw_name: str) -> dict[str, Any]:
    """Parse author names (`Last, First`, `F. M. Last`, `First Last`) into structured components."""
    clean = " ".join(str(raw_name or "").replace("\u00a0", " ").split()).strip()
    if "," in clean:
        parts = [p.strip() for p in clean.split(",", 1)]
        last = _PUNCT_RE.sub("", parts[0].lower()).strip()
        first_side = parts[1] if len(parts) > 1 else ""
        first_tokens = [_PUNCT_RE.sub("", t.lower()).strip() for t in first_side.split() if t.strip()]
    else:
        tokens = [_PUNCT_RE.sub("", t.lower()).strip() for t in clean.split() if t.strip()]
        if not tokens:
            return {"raw": clean, "last": "", "first": "", "first_init": "", "middle_init": "", "is_initial_only": True}
        last = tokens[-1]
        first_tokens = tokens[:-1]

    first = first_tokens[0] if first_tokens else ""
    middle = first_tokens[1] if len(first_tokens) > 1 else ""
    first_init = first[0] if first else ""
    middle_init = middle[0] if middle else ""
    is_initial_only = len(first) <= 1
    return {
        "raw": clean,
        "last": last,
        "first": first,
        "first_init": first_init,
        "middle_init": middle_init,
        "is_initial_only": is_initial_only,
    }


def _author_compatible(p1: dict[str, Any], p2: dict[str, Any], shared_paper: bool) -> bool:
    """Strict non-collision check: never merge distinct researchers sharing only surname/initial."""
    if not p1["last"] or p1["last"] != p2["last"]:
        return False
    if not p1["first_init"] or not p2["first_init"]:
        return shared_paper
    if p1["first_init"] != p2["first_init"]:
        return False
    # Different explicit middle initials disprove identity (e.g., "A. K. Sharma" != "A. R. Sharma")
    if p1["middle_init"] and p2["middle_init"] and p1["middle_init"] != p2["middle_init"]:
        return False
    # If both have full first names, they must match closely (allows minor spelling variance, never Amit vs Ananya!)
    if not p1["is_initial_only"] and not p2["is_initial_only"]:
        if len(p1["first"]) >= _FIRST_NAME_MIN_LEN and len(p2["first"]) >= _FIRST_NAME_MIN_LEN:
            if SequenceMatcher(None, p1["first"], p2["first"]).ratio() < 0.82:
                return False
        return True if p1["first"] == p2["first"] or shared_paper else False
    # One side is initial-only (e.g., "A. Sharma" vs "Aarav Sharma"): require paper/context link
    return shared_paper


def resolve_author_entities(mentions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Cluster author mentions into resolved entities using name parsing + paper provenance."""
    if not mentions:
        return []
    parsed_by_id: dict[str, dict[str, Any]] = {}
    uf_ids = [str(m.get("mention_uid") or f"m_{idx}") for idx, m in enumerate(mentions)]
    uf = _UnionFind(uf_ids)
    blocks: dict[tuple[str, str], list[tuple[str, dict[str, Any]]]] = defaultdict(list)

    for uid, m in zip(uf_ids, mentions, strict=True):
        parsed = parse_author_name(str(m.get("observed_name") or ""))
        parsed["paper_sha"] = str(m.get("paper_sha256") or "")
        parsed["paper_id"] = m.get("paper_id")
        parsed["department"] = m.get("department")
        parsed_by_id[uid] = parsed
        blocks[(parsed["last"], parsed["first_init"])].append((uid, parsed))

    for (_, _), bucket in blocks.items():
        if len(bucket) <= 1:
            continue
        for i in range(len(bucket)):
            uid_a, pa = bucket[i]
            for j in range(i + 1, len(bucket)):
                uid_b, pb = bucket[j]
                shared_paper = bool(pa["paper_sha"] and pa["paper_sha"] == pb["paper_sha"])
                if _author_compatible(pa, pb, shared_paper):
                    uf.union(uid_a, uid_b)

    clusters: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for uid, m in zip(uf_ids, mentions, strict=True):
        clusters[uf.find(uid)].append({**m, "_parsed": parsed_by_id[uid]})

    entities: list[dict[str, Any]] = []
    for root_id, items in clusters.items():
        variants: list[str] = []
        depts: list[str] = []
        pids: list[Any] = []
        best_name = ""
        best_score = -1
        for it in items:
            raw = str(it.get("observed_name") or "").strip()
            if raw and raw not in variants:
                variants.append(raw)
            p = it["_parsed"]
            # Prefer full non-comma natural form as canonical display name
            name_quality = (2 if "," not in raw else 0) + (2 if not p["is_initial_only"] else 0) + len(raw) * 0.01
            if name_quality > best_score:
                best_score = name_quality
                best_name = raw
            d = it.get("department")
            if d and str(d) not in depts:
                depts.append(str(d))
            pid = it.get("paper_id")
            if pid is not None and pid not in pids:
                pids.append(pid)

        p_canon = parse_author_name(best_name)
        norm_key = f"{p_canon['last']}_{p_canon['first_init']}".strip("_")
        eid = "auth_" + hashlib.sha1(f"{best_name}|{'|'.join(sorted(variants))}".encode("utf-8")).hexdigest()[:12]
        entities.append(
            {
                "entity_id": eid,
                "canonical_name": best_name or "Unknown Author",
                "normalized_key": norm_key or "unknown",
                "variant_names": variants,
                "departments": depts,
                "paper_ids": pids,
                "mention_count": len(items),
            }
        )
    entities.sort(key=lambda e: (-e["mention_count"], e["canonical_name"]))
    return entities


def build_and_store_dedup_and_entities(store: Any) -> dict[str, Any]:
    """Run deduplication across `papers` + `external_catalog_records` and store results in PostgreSQL."""
    with store._connect(with_vector=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT record_id, source, title, authors, abstract, doi, arxiv_id, openalex_id
                FROM external_catalog_records
                """
            )
            ext_rows = list(cur.fetchall())

            cur.execute(
                """
                SELECT id AS paper_id, source, title, authors, abstract, doi, arxiv_id, openalex_id
                FROM papers
                WHERE visibility = 'public'
                """
            )
            lib_rows = list(cur.fetchall())

            combined: list[dict[str, Any]] = []
            for r in ext_rows:
                combined.append({**dict(r), "paper_id": None})
            for p in lib_rows:
                combined.append(
                    {
                        "record_id": f"lib_paper_{int(p['paper_id'])}",
                        "paper_id": int(p["paper_id"]),
                        "source": str(p.get("source") or "university_library"),
                        "title": p["title"],
                        "authors": list(p.get("authors") or []),
                        "abstract": p.get("abstract") or "",
                        "doi": p.get("doi"),
                        "arxiv_id": p.get("arxiv_id"),
                        "openalex_id": p.get("openalex_id"),
                    }
                )

            clusters, link_map, pairs = deduplicate_catalog_records(combined)

            cur.execute("DELETE FROM dedup_record_links")
            cur.execute("DELETE FROM dedup_clusters")
            if clusters:
                cur.executemany(
                    """
                    INSERT INTO dedup_clusters (
                        cluster_id, canonical_title, canonical_doi, canonical_arxiv_id,
                        canonical_openalex_id, canonical_paper_id, sources,
                        member_record_ids, match_reasons, similarity_score, updated_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
                    """,
                    [
                        (
                            c["cluster_id"],
                            c["canonical_title"],
                            c["canonical_doi"],
                            c["canonical_arxiv_id"],
                            c["canonical_openalex_id"],
                            c["canonical_paper_id"],
                            Jsonb(c["sources"]),
                            Jsonb(c["member_record_ids"]),
                            Jsonb(c["match_reasons"]),
                            float(c["similarity_score"]),
                        )
                        for c in clusters
                    ],
                )
            if link_map:
                src_by_rid = {str(r["record_id"]): str(r.get("source") or "external") for r in combined}
                cur.executemany(
                    """
                    INSERT INTO dedup_record_links (record_id, cluster_id, source, match_method)
                    VALUES (%s, %s, %s, %s)
                    """,
                    [
                        (rid, cid, src_by_rid.get(rid, "external"), meth)
                        for rid, (cid, meth) in link_map.items()
                    ],
                )

            cur.execute(
                """
                SELECT am.id, am.paper_id, am.paper_sha256, am.observed_name, am.source, am.variant_group
                FROM author_mentions am
                """
            )
            mention_rows = [
                {**dict(m), "mention_uid": f"am_{int(m['id'])}"} for m in cur.fetchall()
            ]
            entities = resolve_author_entities(mention_rows)
            cur.execute("DELETE FROM author_entities")
            if entities:
                cur.executemany(
                    """
                    INSERT INTO author_entities (
                        entity_id, canonical_name, normalized_key, variant_names,
                        departments, paper_ids, mention_count, updated_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, NOW())
                    """,
                    [
                        (
                            e["entity_id"],
                            e["canonical_name"],
                            e["normalized_key"],
                            Jsonb(e["variant_names"]),
                            Jsonb(e["departments"]),
                            Jsonb(e["paper_ids"]),
                            int(e["mention_count"]),
                        )
                        for e in entities
                    ],
                )
        conn.commit()

    multi_source_clusters = sum(1 for c in clusters if len(c["member_record_ids"]) > 1)
    return {
        "total_input_records": len(combined),
        "clusters": len(clusters),
        "multi_source_merged_clusters": multi_source_clusters,
        "predicted_duplicate_pairs": len(pairs),
        "author_entities_resolved": len(entities),
    }
