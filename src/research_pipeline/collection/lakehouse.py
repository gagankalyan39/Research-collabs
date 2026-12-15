"""JSONL and Parquet writer for the Chanakya Research Commons data lakehouse layer."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Sequence

import pandas as pd


def write_table_jsonl_and_parquet(
    rows: Sequence[dict[str, Any]],
    output_dir: Path,
    table_name: str,
) -> tuple[Path, Path]:
    """Write a collection of dicts to both `.jsonl` and `.parquet` for DuckDB/pandas analytics."""
    output_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = output_dir / f"{table_name}.jsonl"
    parquet_path = output_dir / f"{table_name}.parquet"

    with jsonl_path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")

    if rows:
        normalized_rows = []
        for row in rows:
            cleaned: dict[str, Any] = {}
            for k, v in row.items():
                if isinstance(v, (dict, list)):
                    cleaned[k] = json.dumps(v, ensure_ascii=False)
                else:
                    cleaned[k] = v
            normalized_rows.append(cleaned)
        df = pd.DataFrame(normalized_rows)
    else:
        df = pd.DataFrame()
    df.to_parquet(parquet_path, index=False)
    return jsonl_path, parquet_path
