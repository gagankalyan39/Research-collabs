"""CLI for Pipeline A: local acquisition, extraction, chunking, embedding, and pgvector storage."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from research_pipeline.config import Settings
from research_pipeline.models import IngestResult, PaperSource
from research_pipeline.pipeline import ResearchIngestionPipeline
from research_pipeline.rag import ResearchQAPipeline

logging.basicConfig(
    level=logging.WARNING,
    format="%(levelname)s [%(name)s]: %(message)s",
)

app = typer.Typer(
    name="research-pipeline",
    help="Pipeline A: Prepare research papers locally into PostgreSQL + pgvector.",
    no_args_is_help=True,
)
console = Console()


def _render_results(results: list[IngestResult]) -> None:
    if not results:
        console.print("[yellow]No papers were processed.[/yellow]")
        return

    table = Table(title="Pipeline A Ingestion Summary")
    table.add_column("Paper ID", justify="right")
    table.add_column("Source")
    table.add_column("Title", overflow="fold", max_width=48)
    table.add_column("Pages", justify="right")
    table.add_column("Sections", justify="right")
    table.add_column("Passages", justify="right")
    table.add_column("Status")
    table.add_column("Local PDF", overflow="fold", max_width=40)

    for res in results:
        status = "[yellow]Skipped (exists)[/yellow]" if res.skipped else "[green]Stored[/green]"
        table.add_row(
            str(res.paper_id or "-"),
            res.source,
            res.title,
            str(res.page_count),
            str(res.section_count),
            str(res.passage_count),
            status,
            str(res.pdf_path),
        )
    console.print(table)


@app.command("init-db")
def init_db() -> None:
    """Create local folders and initialize PostgreSQL + pgvector tables and indexes."""
    pipeline = ResearchIngestionPipeline(Settings())
    pipeline.init_storage()
    console.print("[green]Local directories and PostgreSQL + pgvector schema are ready.[/green]")


@app.command("ingest-arxiv")
def ingest_arxiv_cmd(
    query: Optional[str] = typer.Option(None, "--query", "-q", help="arXiv search query."),
    arxiv_id: list[str] = typer.Option([], "--id", help="Specific arXiv ID or URL (repeatable)."),
    max_results: int = typer.Option(3, "--max-results", "-n", min=1, max=50),
    force: bool = typer.Option(False, "--force", help="Re-process even if SHA-256 already stored."),
) -> None:
    """Download arXiv PDFs locally and store passages + 384-d embeddings in pgvector."""
    if not query and not arxiv_id:
        raise typer.BadParameter("Provide either --query or at least one --id.")
    pipeline = ResearchIngestionPipeline(Settings())
    results = pipeline.ingest_arxiv(
        query=query,
        arxiv_ids=arxiv_id or None,
        max_results=max_results,
        force=force,
    )
    _render_results(results)


@app.command("ingest-openalex")
def ingest_openalex_cmd(
    query: Optional[str] = typer.Option(None, "--query", "-q", help="OpenAlex search query."),
    work_id: list[str] = typer.Option([], "--id", help="Specific OpenAlex work ID (repeatable)."),
    max_results: int = typer.Option(3, "--max-results", "-n", min=1, max=50),
    force: bool = typer.Option(False, "--force", help="Re-process even if SHA-256 already stored."),
) -> None:
    """Download open-access PDFs via OpenAlex locally and store in pgvector."""
    if not query and not work_id:
        raise typer.BadParameter("Provide either --query or at least one --id.")
    pipeline = ResearchIngestionPipeline(Settings())
    results = pipeline.ingest_openalex(
        query=query,
        work_ids=work_id or None,
        max_results=max_results,
        force=force,
    )
    _render_results(results)


@app.command("ingest-pdf")
def ingest_pdf_cmd(
    pdf_path: Path = typer.Argument(..., exists=True, dir_okay=False, help="Path to a local PDF."),
    source: PaperSource = typer.Option("university_library", "--source", help="Source label."),
    title: Optional[str] = typer.Option(None, "--title", help="Optional explicit paper title."),
    no_copy: bool = typer.Option(False, "--no-copy", help="Reference PDF in place instead of copying to data/papers."),
    force: bool = typer.Option(False, "--force", help="Re-process even if SHA-256 already stored."),
) -> None:
    """Ingest a single university library or local PDF into local storage + pgvector."""
    pipeline = ResearchIngestionPipeline(Settings())
    result = pipeline.ingest_local_pdf(
        pdf_path,
        source=source,
        title=title,
        copy_to_store=not no_copy,
        force=force,
    )
    _render_results([result])


@app.command("ingest-library")
def ingest_library_cmd(
    library_dir: Optional[Path] = typer.Option(None, "--dir", help="Directory containing library PDFs."),
    source: PaperSource = typer.Option("university_library", "--source", help="Source label."),
    no_copy: bool = typer.Option(False, "--no-copy", help="Reference PDFs in place instead of copying to data/papers."),
    force: bool = typer.Option(False, "--force", help="Re-process even if SHA-256 already stored."),
) -> None:
    """Scan local university library folder (`data/library/` by default) and ingest all PDFs."""
    pipeline = ResearchIngestionPipeline(Settings())
    target_dir = library_dir or pipeline.settings.library_inbox_dir
    results = pipeline.ingest_library_dir(
        library_dir,
        source=source,
        copy_to_store=not no_copy,
        force=force,
    )
    if not results:
        console.print(
            f"[yellow]No PDF files found in '{target_dir}'. "
            "Place .pdf files in data/library/ and re-run.[/yellow]"
        )
        return
    _render_results(results)


@app.command("collect-commons")
def collect_commons_cmd(
    target_papers: int = typer.Option(560, "--target-papers", min=10, max=2000, help="Target number of open-access PDFs for data/library/."),
    seed: int = typer.Option(42, "--seed", help="Random seed for synthetic campus activity."),
    skip_ingest: bool = typer.Option(False, "--skip-ingest", help="Only collect files and generate Parquet/JSONL without loading PostgreSQL."),
) -> None:
    """Collect 500+ library PDFs, RSS articles, citation graph & synthetic Chanakya Commons data."""
    from research_pipeline.collection import run_full_collection

    logging.getLogger().setLevel(logging.INFO)
    manifest = run_full_collection(
        Settings(),
        target_papers=target_papers,
        seed=seed,
        skip_ingest=skip_ingest,
    )
    table = Table(title="Research Commons for XYZ University — Data Collection Summary")
    table.add_column("Dataset / Metric")
    table.add_column("Count", justify="right")

    gt_counts = manifest["ground_truth_counts"]
    sf = manifest["scholarly_fetch"]
    table.add_row("Local library PDFs (data/library/)", str(sf["library_pdf_count"]))
    table.add_row("Citation edges (OpenAlex)", f"{sf['citation_edges_count']} ({sf['internal_citation_edges']} internal)")
    table.add_row("Curated RSS articles", str(gt_counts["rss_articles"]))
    table.add_row("University members (across 8 depts)", str(gt_counts["members"]))
    table.add_row("Follow links", str(gt_counts["follows"]))
    table.add_row("Library saves", str(gt_counts["library_saves"]))
    table.add_row("Posts + comments", f"{gt_counts['posts_and_comments_total']} ({gt_counts['posts']} posts, {gt_counts['comments']} comments)")
    table.add_row("Activity events (save/view/search)", str(gt_counts["activity_events"]))
    table.add_row("Planted duplicate pairs", str(gt_counts["planted_duplicate_pairs"]))
    table.add_row("Planted author variant groups", str(gt_counts["planted_author_variant_groups"]))
    table.add_row("Planted spam accounts / topic spikes", f"{gt_counts['spam_accounts']} / {gt_counts['planted_topic_spikes']}")
    console.print(table)
    if manifest.get("postgres_counts"):
        console.print(f"[green]PostgreSQL commons counts:[/green] {manifest['postgres_counts']}")
    console.print(f"[cyan]Manifest written to:[/cyan] {manifest['commons_dir']}/collection_manifest.json")


@app.command("status")
def status_cmd(limit: int = typer.Option(20, "--limit", min=1, max=200)) -> None:
    """Inspect locally stored papers, passage counts, and source breakdown in PostgreSQL."""
    pipeline = ResearchIngestionPipeline(Settings())
    pipeline.init_storage()
    stats = pipeline.store.get_stats()
    papers = pipeline.store.list_papers(limit=limit)

    console.print(
        f"[bold]Local Store:[/bold] {stats['paper_count']} papers, "
        f"{stats['passage_count']} embedded passages | Sources: {stats['by_source'] or '{}'}"
    )
    if not papers:
        return

    table = Table(title="Stored Research Papers")
    table.add_column("ID", justify="right")
    table.add_column("Source")
    table.add_column("Year", justify="right")
    table.add_column("Pages", justify="right")
    table.add_column("Passages", justify="right")
    table.add_column("Title", overflow="fold", max_width=52)
    table.add_column("Local PDF Path", overflow="fold", max_width=42)

    for row in papers:
        table.add_row(
            str(row["id"]),
            str(row["source"]),
            str(row["published_year"] or "-"),
            str(row["page_count"]),
            str(row["passage_count"]),
            str(row["title"]),
            str(row["pdf_path"]),
        )
    console.print(table)


@app.command("reindex")
def reindex_cmd() -> None:
    """Re-extract, re-chunk, and re-embed all papers already stored locally."""
    pipeline = ResearchIngestionPipeline(Settings())
    results = pipeline.reindex_all()
    _render_results(results)


@app.command("retrieve")
def retrieve_cmd(
    question: str = typer.Argument(..., help="Research question to search in pgvector."),
    top_k: int = typer.Option(5, "--top-k", "-k", min=1, max=25),
    source: Optional[PaperSource] = typer.Option(None, "--source", help="Filter by paper source."),
    paper_id: Optional[int] = typer.Option(None, "--paper-id", min=1, help="Filter by specific paper ID."),
) -> None:
    """Pipeline B (steps 1-4): embed question and retrieve top-k matching passages."""
    qa = ResearchQAPipeline(Settings())
    hits = qa.retrieve(question, top_k=top_k, source_filter=source, paper_id=paper_id)
    if not hits:
        console.print("[yellow]No passages found in local PostgreSQL + pgvector.[/yellow]")
        return

    table = Table(title="Retrieved Passages (pgvector)")
    table.add_column("Label")
    table.add_column("Sim", justify="right")
    table.add_column("Title", overflow="fold", max_width=36)
    table.add_column("Section / Pages", overflow="fold", max_width=24)
    table.add_column("Passage", overflow="fold", max_width=64)

    for hit in hits:
        pages = f"p.{hit.page_start}" if hit.page_start == hit.page_end else f"pp.{hit.page_start}-{hit.page_end}"
        table.add_row(
            f"[{hit.citation_id}]",
            f"{hit.similarity:.3f}",
            hit.title,
            f"{hit.section_title or 'Body'} ({pages})",
            hit.passage[:280] + ("..." if len(hit.passage) > 280 else ""),
        )
    console.print(table)


@app.command("ask")
def ask_cmd(
    question: str = typer.Argument(..., help="Research question to answer via Gemini API."),
    top_k: int = typer.Option(6, "--top-k", "-k", min=1, max=25),
    source: Optional[PaperSource] = typer.Option(None, "--source", help="Filter by paper source."),
    paper_id: Optional[int] = typer.Option(None, "--paper-id", min=1, help="Filter by specific paper ID."),
    full_document: bool = typer.Option(
        False,
        "--full-document",
        help="Read the whole document page-by-page instead of only top-k passages.",
    ),
) -> None:
    """Pipeline B (steps 1-6): retrieve evidence and generate a cited answer via Gemini API."""
    qa = ResearchQAPipeline(Settings())
    result = qa.ask(
        question,
        top_k=top_k,
        source_filter=source,
        paper_id=paper_id,
        full_document=full_document,
    )
    console.print(f"\n[bold cyan]Answer[/bold cyan] (model: {result.model or 'none'}):\n{result.answer}\n")
    if result.verified_citations:
        console.print(f"[bold]Verified citations:[/bold] {', '.join(result.verified_citations)}")
    for src in result.sources:
        marker = "[green]*[/green]" if src.cited else " "
        pages = f"p.{src.page_start}" if src.page_start == src.page_end else f"pp.{src.page_start}-{src.page_end}"
        console.print(f"{marker} [{src.citation_id}] {src.title} ({src.year or 'n/a'}) — {src.section_title or 'Body'}, {pages} (sim={src.similarity:.3f})")


@app.command("seed-platform")
def seed_platform_cmd() -> None:
    """Idempotently initialize schema, seed the 16 research interests, and link posts."""
    from research_pipeline.db import seed_commons_platform
    from research_pipeline.storage import PostgresVectorStore

    cfg = Settings()
    store = PostgresVectorStore(cfg.database_url, embedding_dim=cfg.embedding_dimension)
    store.ensure_schema()
    res = seed_commons_platform(cfg.database_url)
    console.print(f"[green]Platform seed complete:[/green] {res}")


@app.command("refresh-external")
def refresh_external_cmd(
    max_new_papers: int = typer.Option(0, "--max-new-papers", min=0, max=30, help="Download at most N net-new arXiv papers."),
    no_rss: bool = typer.Option(False, "--no-rss", help="Skip curated RSS/Atom feed refresh."),
    schedule_minutes: int = typer.Option(0, "--schedule-minutes", min=0, help="If >0, run recurring scheduler every N minutes."),
    max_runs: Optional[int] = typer.Option(None, "--max-runs", min=1, help="Optional loop cap when --schedule-minutes is set."),
) -> None:
    """Incrementally refresh RSS feeds & scholarly sources without duplicating stored records."""
    from research_pipeline.collection.runner import run_incremental_refresh, run_scheduled_refresh_loop

    logging.getLogger().setLevel(logging.INFO)
    cfg = Settings()
    if schedule_minutes > 0:
        runs = run_scheduled_refresh_loop(
            cfg,
            interval_minutes=schedule_minutes,
            max_new_papers=max_new_papers,
            max_runs=max_runs,
        )
        console.print(f"[green]Completed {len(runs)} scheduled refresh cycle(s).[/green]")
        return
    summary = run_incremental_refresh(cfg, include_rss=not no_rss, max_new_papers=max_new_papers)
    console.print(f"[green]Incremental refresh complete:[/green] {summary}")


@app.command("build-mining")
def build_mining_cmd() -> None:
    """Build search embeddings, MinHash+LSH dedup clusters, author entities, PageRank, FP-Growth co-saves & trend alerts."""
    from research_pipeline.mining import (
        backfill_search_embeddings,
        build_and_store_dedup_and_entities,
        compute_and_store_pagerank,
        rebuild_cosave_matrix,
        refresh_trends_and_monitoring,
    )
    from research_pipeline.storage.commons_store import CommonsRepository

    cfg = Settings()
    pipe = ResearchIngestionPipeline(cfg)
    pipe.init_storage()
    CommonsRepository(pipe.store).sync_public_papers_to_shared_library()
    emb = backfill_search_embeddings(pipe.store, pipe.embedder, max_per_table=2500)
    dedup = build_and_store_dedup_and_entities(pipe.store)
    graph = compute_and_store_pagerank(pipe.store)
    cosave = rebuild_cosave_matrix(pipe.store)
    trends = refresh_trends_and_monitoring(pipe.store, window_days=7)
    console.print(f"[green]Embeddings backfilled:[/green] {emb}")
    console.print(f"[green]Dedup & Entities:[/green] {dedup}")
    console.print(f"[green]Citation PageRank:[/green] {graph}")
    console.print(f"[green]Co-save FP-Growth + Item-CF:[/green] {cosave}")
    console.print(f"[green]Trend Spikes Detected:[/green] {len(trends.get('spike_episodes') or [])}")


@app.command("evaluate")
def evaluate_cmd(
    output: Optional[Path] = typer.Option(None, "--output", "-o", help="Optional JSON output file path."),
) -> None:
    """Run quantitative evaluation across Search, Dedup, Researchers, Recs, Trends, Spam & RAG baselines."""
    import json
    from research_pipeline.evaluation.benchmark import run_all_evaluations

    cfg = Settings()
    pipe = ResearchIngestionPipeline(cfg)
    qa = ResearchQAPipeline(cfg, embedder=pipe.embedder, store=pipe.store)
    results = run_all_evaluations(cfg, store=pipe.store, embedder=pipe.embedder, qa_pipe=qa)
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        console.print(f"[cyan]Saved evaluation report to {output}[/cyan]")
    console.print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    app()
