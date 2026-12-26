"""Benchmark Q1-Q6 and the anti-pattern pairs across the three warehouse engines.

Usage:
    python scripts/02_run_benchmarks.py --mode full
    python scripts/02_run_benchmarks.py --mode sample --runs 3 --results-dir results_sample
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import decimal
import math
import platform
import sqlite3
import statistics
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import duckdb

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FLOAT_TOLERANCE = 1e-3
ENGINES = ("sqlite_raw", "sqlite_indexed", "duckdb_parquet")

QUERIES = {
    "q1_pitch_sequencing": "Q1 Pitch sequencing",
    "q2_fatigue_tto": "Q2 Fatigue / times through the order",
    "q3_leverage_counts": "Q3 Leverage and count states",
    "q4_catcher_framing": "Q4 Catcher framing",
    "q5_batspeed_trends": "Q5 Bat speed trends",
    "q6_pitcher_lookup": "Q6 Pitcher lookup",
}

ANTIPATTERNS = {
    "ap1": (
        "Non-sargable predicate vs sargable predicate",
        "ap1_bad_non_sargable",
        "ap1_good_sargable",
    ),
    "ap2": (
        "Correlated subquery vs window function",
        "ap2_bad_correlated",
        "ap2_good_window",
    ),
}

BENCHMARK_COLUMNS = [
    "query_id",
    "query_label",
    "row_count",
    "sqlite_raw_ms",
    "sqlite_indexed_ms",
    "duckdb_parquet_ms",
    "sqlite_index_speedup",
    "duckdb_vs_raw_speedup",
    "duckdb_vs_indexed_speedup",
    "sqlite_raw_plan_summary",
    "sqlite_indexed_plan_summary",
    "parity_ok",
]

ANTIPATTERN_COLUMNS = [
    "pair_id",
    "label",
    "row_count",
    "bad_ms",
    "good_ms",
    "speedup",
    "bad_plan_summary",
    "good_plan_summary",
    "parity_ok",
]


class ParityError(RuntimeError):
    """Two result sets that must be equivalent differ."""


@dataclass
class ResultSet:
    columns: list[str]
    rows: list[tuple]


@dataclass
class TimedRun:
    result: ResultSet
    median_ms: float
    min_ms: float
    max_ms: float

    @property
    def row_count(self) -> int:
        return len(self.result.rows)


@dataclass(frozen=True)
class PlanNode:
    node_id: int
    parent_id: int
    detail: str


def default_data_dir(mode: str) -> Path:
    return PROJECT_ROOT / "data" / mode


def resolve_path(value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else PROJECT_ROOT / path


def open_sqlite(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise FileNotFoundError(f"SQLite warehouse not found: {path}")
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)


def open_duckdb(parquet_dir: Path) -> duckdb.DuckDBPyConnection:
    if not parquet_dir.is_dir():
        raise FileNotFoundError(f"Parquet directory not found: {parquet_dir}")
    base = parquet_dir.resolve().as_posix().replace("'", "''")
    conn = duckdb.connect(":memory:")
    conn.execute(
        "CREATE TEMP VIEW fact_pitches AS SELECT * FROM read_parquet("
        f"'{base}/fact_pitches/game_year=*/*.parquet', hive_partitioning=true)"
    )
    for table in ("dim_games", "dim_players", "dim_pitch_types"):
        conn.execute(
            f"CREATE TEMP VIEW {table} AS SELECT * FROM read_parquet('{base}/{table}.parquet')"
        )
    return conn


def open_engines(data_dir: Path) -> dict:
    return {
        "sqlite_raw": open_sqlite(data_dir / "warehouse_raw.sqlite"),
        "sqlite_indexed": open_sqlite(data_dir / "warehouse_indexed.sqlite"),
        "duckdb_parquet": open_duckdb(data_dir / "parquet"),
    }


def load_sql(sql_dir: Path, folder: str, name: str) -> str:
    return (sql_dir / folder / f"{name}.sql").read_text(encoding="utf-8-sig")


def execute(conn, sql: str) -> ResultSet:
    cursor = conn.execute(sql)
    rows = cursor.fetchall()
    return ResultSet([column[0] for column in cursor.description], rows)


def run_timed(conn, sql: str, warmup: int, runs: int) -> TimedRun:
    for _ in range(warmup):
        execute(conn, sql)
    timings = []
    for _ in range(runs):
        start = time.perf_counter()
        result = execute(conn, sql)
        timings.append((time.perf_counter() - start) * 1000.0)
    return TimedRun(result, statistics.median(timings), min(timings), max(timings))


def normalize_cell(value):
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, decimal.Decimal):
        value = float(value)
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, (dt.date, dt.datetime)):
        return str(value)
    return value


def cells_match(left, right) -> bool:
    left, right = normalize_cell(left), normalize_cell(right)
    if left is None or right is None:
        return left is right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        if isinstance(left, float) or isinstance(right, float):
            return left == right or abs(left - right) <= FLOAT_TOLERANCE
    return left == right


def assert_parity(name: str, left_name: str, left: ResultSet, right_name: str, right: ResultSet) -> None:
    pair = f"{name}: {left_name} vs {right_name}"
    if left.columns != right.columns:
        raise ParityError(f"{pair}: columns differ: {left.columns} != {right.columns}")
    if len(left.rows) != len(right.rows):
        raise ParityError(f"{pair}: row counts differ: {len(left.rows)} != {len(right.rows)}")
    for row_number, (left_row, right_row) in enumerate(zip(left.rows, right.rows), start=1):
        for column, left_cell, right_cell in zip(left.columns, left_row, right_row):
            if not cells_match(left_cell, right_cell):
                raise ParityError(
                    f"{pair}: row {row_number}, column {column!r}: {left_cell!r} != {right_cell!r}; "
                    f"rows: {left_row!r} vs {right_row!r}"
                )


def sqlite_plan(conn: sqlite3.Connection, sql: str) -> list[PlanNode]:
    rows = conn.execute(f"EXPLAIN QUERY PLAN {sql}").fetchall()
    return [PlanNode(node_id, parent_id, detail) for node_id, parent_id, _, detail in rows]


def format_sqlite_plan(nodes: list[PlanNode]) -> str:
    children: dict[int, list[PlanNode]] = {}
    for node in nodes:
        children.setdefault(node.parent_id, []).append(node)
    lines = ["QUERY PLAN"]

    def walk(parent_id: int, prefix: str) -> None:
        siblings = children.get(parent_id, [])
        for position, node in enumerate(siblings, start=1):
            is_last = position == len(siblings)
            lines.append(f"{prefix}{'`--' if is_last else '|--'}{node.detail}")
            walk(node.node_id, prefix + ("   " if is_last else "|  "))

    walk(0, "")
    return "\n".join(lines)


def summarize_sqlite_plan(nodes: list[PlanNode]) -> str:
    operations = ("SCAN", "SEARCH", "USE TEMP B-TREE", "CORRELATED")
    return " | ".join(node.detail for node in nodes if node.detail.startswith(operations))


def duckdb_plan(conn: duckdb.DuckDBPyConnection, sql: str) -> str:
    rows = conn.execute(f"EXPLAIN {sql}").fetchall()
    return "\n".join(str(row[-1]).rstrip() for row in rows)


def benchmark_query(engines: dict, query_id: str, sql: str, warmup: int, runs: int) -> dict:
    timed = {name: run_timed(engines[name], sql, warmup, runs) for name in ENGINES}
    for left, right in (
        ("sqlite_raw", "sqlite_indexed"),
        ("sqlite_raw", "duckdb_parquet"),
        ("sqlite_indexed", "duckdb_parquet"),
    ):
        assert_parity(query_id, left, timed[left].result, right, timed[right].result)
    return {
        "timed": timed,
        "raw_plan": sqlite_plan(engines["sqlite_raw"], sql),
        "indexed_plan": sqlite_plan(engines["sqlite_indexed"], sql),
        "duckdb_plan": duckdb_plan(engines["duckdb_parquet"], sql),
    }


def benchmark_antipattern(
    conn: sqlite3.Connection, pair_id: str, bad_sql: str, good_sql: str, warmup: int, runs: int
) -> dict:
    bad = run_timed(conn, bad_sql, warmup, runs)
    good = run_timed(conn, good_sql, warmup, runs)
    assert_parity(pair_id, "bad", bad.result, "good", good.result)
    return {
        "bad": bad,
        "good": good,
        "bad_plan": sqlite_plan(conn, bad_sql),
        "good_plan": sqlite_plan(conn, good_sql),
    }


def benchmark_row(query_id: str, bench: dict) -> dict:
    raw, indexed, duck = (bench["timed"][name] for name in ENGINES)
    return {
        "query_id": query_id,
        "query_label": QUERIES[query_id],
        "row_count": indexed.row_count,
        "sqlite_raw_ms": round(raw.median_ms, 3),
        "sqlite_indexed_ms": round(indexed.median_ms, 3),
        "duckdb_parquet_ms": round(duck.median_ms, 3),
        "sqlite_index_speedup": round(raw.median_ms / indexed.median_ms, 2),
        "duckdb_vs_raw_speedup": round(raw.median_ms / duck.median_ms, 2),
        "duckdb_vs_indexed_speedup": round(indexed.median_ms / duck.median_ms, 2),
        "sqlite_raw_plan_summary": summarize_sqlite_plan(bench["raw_plan"]),
        "sqlite_indexed_plan_summary": summarize_sqlite_plan(bench["indexed_plan"]),
        "parity_ok": True,
    }


def antipattern_row(pair_id: str, bench: dict) -> dict:
    bad, good = bench["bad"], bench["good"]
    return {
        "pair_id": pair_id,
        "label": ANTIPATTERNS[pair_id][0],
        "row_count": good.row_count,
        "bad_ms": round(bad.median_ms, 3),
        "good_ms": round(good.median_ms, 3),
        "speedup": round(bad.median_ms / good.median_ms, 2),
        "bad_plan_summary": summarize_sqlite_plan(bench["bad_plan"]),
        "good_plan_summary": summarize_sqlite_plan(bench["good_plan"]),
        "parity_ok": True,
    }


def write_csv(path: Path, columns: list[str], rows) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(columns)
        writer.writerows(rows)


def timing_table(timed: dict[str, TimedRun]) -> list[str]:
    lines = [
        "| Variant | Median ms | Min ms | Max ms | Rows |",
        "|---|---:|---:|---:|---:|",
    ]
    for name, run in timed.items():
        lines.append(
            f"| `{name}` | {run.median_ms:.3f} | {run.min_ms:.3f} | {run.max_ms:.3f} | {run.row_count} |"
        )
    return lines


def plan_block(title: str, plan: str) -> list[str]:
    return ["", f"**{title}**", "", "```text", plan, "```"]


def render_plans(args: argparse.Namespace, threads: int, benches: dict, pairs: dict) -> str:
    lines = [
        "# Query Execution Plans",
        "",
        f"- Mode: `{args.mode}`; {args.warmup} discarded warmup run(s), {args.runs} timed run(s) per variant",
        f"- Python {platform.python_version()}, SQLite {sqlite3.sqlite_version}, "
        f"DuckDB {duckdb.__version__} ({threads} threads)",
        f"- Platform: {platform.platform()}",
        "- Timings include fetching all result rows into Python.",
    ]
    for query_id, bench in benches.items():
        lines += ["", f"## {QUERIES[query_id]} (`{query_id}`)", ""]
        lines += timing_table(bench["timed"])
        lines += plan_block("SQLite raw: EXPLAIN QUERY PLAN", format_sqlite_plan(bench["raw_plan"]))
        lines += plan_block("SQLite indexed: EXPLAIN QUERY PLAN", format_sqlite_plan(bench["indexed_plan"]))
        lines += plan_block("DuckDB partitioned Parquet: EXPLAIN", bench["duckdb_plan"])
    for pair_id, bench in pairs.items():
        label, bad_name, good_name = ANTIPATTERNS[pair_id]
        lines += ["", f"## {pair_id.upper()} {label}", ""]
        lines += timing_table({bad_name: bench["bad"], good_name: bench["good"]})
        lines += plan_block(f"Bad ({bad_name}): EXPLAIN QUERY PLAN", format_sqlite_plan(bench["bad_plan"]))
        lines += plan_block(f"Good ({good_name}): EXPLAIN QUERY PLAN", format_sqlite_plan(bench["good_plan"]))
    return "\n".join(lines) + "\n"


def print_summary(benchmark_rows: list[dict], antipattern_rows: list[dict]) -> None:
    print()
    print(
        f"{'query':<22}{'rows':>8}{'raw ms':>12}{'indexed ms':>12}{'duckdb ms':>12}"
        f"{'idx x':>10}{'duck/raw x':>12}{'duck/idx x':>12}"
    )
    for row in benchmark_rows:
        print(
            f"{row['query_id']:<22}{row['row_count']:>8}{row['sqlite_raw_ms']:>12.2f}"
            f"{row['sqlite_indexed_ms']:>12.2f}{row['duckdb_parquet_ms']:>12.2f}"
            f"{row['sqlite_index_speedup']:>10.2f}{row['duckdb_vs_raw_speedup']:>12.2f}"
            f"{row['duckdb_vs_indexed_speedup']:>12.2f}"
        )
    print()
    print(f"{'pair':<8}{'rows':>8}{'bad ms':>12}{'good ms':>12}{'speedup x':>12}  label")
    for row in antipattern_rows:
        print(
            f"{row['pair_id']:<8}{row['row_count']:>8}{row['bad_ms']:>12.2f}"
            f"{row['good_ms']:>12.2f}{row['speedup']:>12.2f}  {row['label']}"
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--mode", choices=("full", "sample"), default="full")
    parser.add_argument("--data-dir", help="defaults to data/full or data/sample, by --mode")
    parser.add_argument("--sql-dir", default="sql")
    parser.add_argument("--results-dir", help="defaults to results (full) or results_sample (sample)")
    parser.add_argument("--runs", type=int, default=5, help="timed iterations per variant")
    parser.add_argument("--warmup", type=int, default=1, help="discarded iterations per variant")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be at least 1")
    if args.warmup < 0:
        parser.error("--warmup must not be negative")
    return args


def main() -> int:
    args = parse_args()
    data_dir = resolve_path(args.data_dir) if args.data_dir else default_data_dir(args.mode)
    sql_dir = resolve_path(args.sql_dir)
    results_dir = resolve_path(args.results_dir) if args.results_dir else PROJECT_ROOT / (
        "results" if args.mode == "full" else "results_sample"
    )

    query_sql = {query_id: load_sql(sql_dir, "queries", query_id) for query_id in QUERIES}
    pair_sql = {
        pair_id: (load_sql(sql_dir, "antipatterns", bad), load_sql(sql_dir, "antipatterns", good))
        for pair_id, (_, bad, good) in ANTIPATTERNS.items()
    }

    engines = open_engines(data_dir)
    try:
        threads = engines["duckdb_parquet"].execute("SELECT current_setting('threads')").fetchone()[0]
        benches = {}
        for query_id, sql in query_sql.items():
            print(f"Benchmarking {query_id} ...", flush=True)
            benches[query_id] = benchmark_query(engines, query_id, sql, args.warmup, args.runs)
        pairs = {}
        for pair_id, (bad_sql, good_sql) in pair_sql.items():
            print(f"Benchmarking {pair_id} (bad vs good) ...", flush=True)
            pairs[pair_id] = benchmark_antipattern(
                engines["sqlite_indexed"], pair_id, bad_sql, good_sql, args.warmup, args.runs
            )
    finally:
        for conn in engines.values():
            conn.close()

    benchmark_rows = [benchmark_row(query_id, bench) for query_id, bench in benches.items()]
    antipattern_rows = [antipattern_row(pair_id, bench) for pair_id, bench in pairs.items()]

    results_dir.mkdir(parents=True, exist_ok=True)
    for query_id, bench in benches.items():
        result = bench["timed"]["sqlite_indexed"].result
        write_csv(results_dir / f"{query_id}.csv", result.columns, result.rows)
    write_csv(
        results_dir / "benchmark_summary.csv",
        BENCHMARK_COLUMNS,
        ([row[column] for column in BENCHMARK_COLUMNS] for row in benchmark_rows),
    )
    write_csv(
        results_dir / "antipattern_summary.csv",
        ANTIPATTERN_COLUMNS,
        ([row[column] for column in ANTIPATTERN_COLUMNS] for row in antipattern_rows),
    )
    (results_dir / "query_plans.md").write_text(
        render_plans(args, threads, benches, pairs), encoding="utf-8"
    )

    print_summary(benchmark_rows, antipattern_rows)
    print(f"\nResults written to {results_dir}")
    print("BENCHMARKS_OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
