"""Warehouse integrity, cross-engine parity and query-plan tests.

Usage:
    python tests/test_sql_warehouse.py --mode sample
    python tests/test_sql_warehouse.py --mode full --check-results
"""

from __future__ import annotations

import argparse
import csv
import importlib.util
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def load_benchmark_module():
    path = PROJECT_ROOT / "scripts" / "02_run_benchmarks.py"
    spec = importlib.util.spec_from_file_location("run_benchmarks", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


bench = load_benchmark_module()

TABLES = ("dim_games", "dim_players", "dim_pitch_types", "fact_pitches")
FULL_ROW_COUNT = 2_123_954
SAMPLE_MIN_ROWS = 10_000
EXPECTED_YEARS = [2024, 2025, 2026]
EXPECTED_INDEXES = {
    "idx_fact_year_seq",
    "idx_fact_year_fatigue",
    "idx_fact_year_leverage",
    "idx_fact_framing_taken",
    "idx_fact_batspeed",
    "idx_fact_pitcher_lookup",
    "idx_games_year_date",
}
PITCHER_LOOKUP_RE = re.compile(r"SEARCH (?:fact_pitches|f) USING COVERING INDEX idx_fact_pitcher_lookup\b")
FACT_SCAN_RE = re.compile(r"SCAN (?:fact_pitches|f)\b")

FOREIGN_KEYS = (
    ("game_pk", "dim_games", False),
    ("pitcher_id", "dim_players", False),
    ("batter_id", "dim_players", False),
    ("catcher_id", "dim_players", True),
    ("pitch_type", "dim_pitch_types", True),
)

DOMAIN_VIOLATIONS = {
    "game_year in 2024-2026": "game_year IS NULL OR game_year NOT IN (2024, 2025, 2026)",
    "is_swing in (0, 1)": "is_swing IS NULL OR is_swing NOT IN (0, 1)",
    "is_whiff in (0, 1)": "is_whiff IS NULL OR is_whiff NOT IN (0, 1)",
    "is_whiff <= is_swing": "is_whiff > is_swing",
    "on_1b in (0, 1)": "on_1b IS NULL OR on_1b NOT IN (0, 1)",
    "on_2b in (0, 1)": "on_2b IS NULL OR on_2b NOT IN (0, 1)",
    "on_3b in (0, 1)": "on_3b IS NULL OR on_3b NOT IN (0, 1)",
    "release_speed in [15, 110]": "release_speed < 15.0 OR release_speed > 110.0",
    "arm_angle in [-90, 180]": "arm_angle < -90.0 OR arm_angle > 180.0",
    "bat_speed in [0, 120]": "bat_speed < 0.0 OR bat_speed > 120.0",
}


class Report:
    def __init__(self) -> None:
        self.passed = 0
        self.failed = 0

    def check(self, name: str, test) -> None:
        try:
            test()
        except Exception as error:
            self.failed += 1
            print(f"  FAIL {name}: {type(error).__name__}: {error}")
        else:
            self.passed += 1
            print(f"  PASS {name}")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def scalar(conn, sql: str):
    return conn.execute(sql).fetchone()[0]


def primary_key(sqlite_conn, table: str) -> str:
    keys = [row[1] for row in sqlite_conn.execute(f"PRAGMA table_info({table})") if row[5]]
    require(len(keys) == 1, f"{table} must have a single-column primary key, found {keys}")
    return keys[0]


def column_values(result, column: str) -> list:
    require(column in result.columns, f"column {column!r} missing from {result.columns}")
    position = result.columns.index(column)
    return [row[position] for row in result.rows]


def require_range(result, column: str, low: float, high: float) -> None:
    values = [value for value in column_values(result, column) if value is not None]
    require(bool(values), f"{column} has no non-null values")
    outside = [value for value in values if not low <= value <= high]
    require(not outside, f"{column} outside [{low}, {high}]: {outside[:5]}")


def require_cells(result, *expected: str) -> None:
    cells = {cell for row in result.rows for cell in row if isinstance(cell, str)}
    missing = [value for value in expected if value not in cells]
    require(not missing, f"values missing from output: {missing}")


def test_schema(report: Report, engines: dict, mode: str) -> None:
    print("\n[1] Schema & star integrity")
    indexed = engines["sqlite_indexed"]

    for name in ("sqlite_raw", "sqlite_indexed"):

        def tables_exist(conn=engines[name]):
            found = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            missing = sorted(set(TABLES) - found)
            require(not missing, f"missing tables: {missing}")

        report.check(f"{name}: all 4 tables exist", tables_exist)

    for table in TABLES:

        def counts_match(table=table):
            counts = {name: scalar(conn, f"SELECT COUNT(*) FROM {table}") for name, conn in engines.items()}
            require(len(set(counts.values())) == 1, f"row counts differ: {counts}")
            require(counts["sqlite_raw"] > 0, "table is empty")

        report.check(f"{table}: identical row counts across engines", counts_match)

    def expected_size():
        count = scalar(indexed, "SELECT COUNT(*) FROM fact_pitches")
        if mode == "full":
            require(count == FULL_ROW_COUNT, f"expected {FULL_ROW_COUNT} rows, found {count}")
        else:
            require(count >= SAMPLE_MIN_ROWS, f"expected at least {SAMPLE_MIN_ROWS} rows, found {count}")

    report.check(f"fact_pitches: expected {mode} row count", expected_size)

    for name, conn in engines.items():

        def distinct_years(conn=conn):
            years = [row[0] for row in conn.execute(
                "SELECT DISTINCT game_year FROM fact_pitches ORDER BY game_year"
            ).fetchall()]
            require(years == EXPECTED_YEARS, f"expected {EXPECTED_YEARS}, found {years}")

        def no_duplicates(conn=conn):
            duplicates = scalar(
                conn,
                "SELECT COUNT(*) FROM (SELECT 1 FROM fact_pitches "
                "GROUP BY game_pk, at_bat_number, pitch_number HAVING COUNT(*) > 1) AS duplicated",
            )
            require(duplicates == 0, f"{duplicates} duplicated pitch keys")

        report.check(f"{name}: 3 distinct game_year values", distinct_years)
        report.check(f"{name}: no duplicate pitch keys", no_duplicates)

        for column, dimension, nullable in FOREIGN_KEYS:

            def no_orphans(conn=conn, column=column, dimension=dimension, nullable=nullable):
                key = primary_key(indexed, dimension)
                orphans = scalar(
                    conn,
                    f"SELECT COUNT(*) FROM fact_pitches AS f LEFT JOIN {dimension} AS d "
                    f"ON d.{key} = f.{column} WHERE d.{key} IS NULL"
                    + (f" AND f.{column} IS NOT NULL" if nullable else ""),
                )
                require(orphans == 0, f"{orphans} fact rows without a {dimension} match")

            report.check(f"{name}: fact_pitches.{column} -> {dimension}", no_orphans)

        for label, violation in DOMAIN_VIOLATIONS.items():

            def in_domain(conn=conn, violation=violation):
                count = scalar(conn, f"SELECT COUNT(*) FROM fact_pitches WHERE {violation}")
                require(count == 0, f"{count} violating rows")

            report.check(f"{name}: {label}", in_domain)


def check_q1(result) -> None:
    require_range(result, "whiff_pct", 0, 100)


def check_q2(result) -> None:
    missing = {"1", "2", "3+"} - set(column_values(result, "tto_bucket"))
    require(not missing, f"tto_bucket values missing: {sorted(missing)}")


def check_q3(result) -> None:
    require_cells(result, "Two-Strike", "RISP")


def check_q4(result) -> None:
    years = set(column_values(result, "game_year"))
    require(len(years) > 1, f"expected several years, found {years}")
    require_range(result, "called_strike_pct", 0, 100)


def check_q5(result) -> None:
    require_range(result, "bat_speed_pctile", 0, 100)
    require_range(result, "hard_hit_pct", 0, 100)
    require_range(result, "avg_xwobacon", 0, 2)


def check_q6(result) -> None:
    others = [row for row in result.rows if "Alcantara, Sandy" not in row]
    require(not others, f"rows for another pitcher: {others[:3]}")
    require_range(result, "avg_velo_mph", 75, 105)


BASEBALL_CHECKS = {
    "q1_pitch_sequencing": ("whiff_pct in [0, 100]", check_q1),
    "q2_fatigue_tto": ("tto_bucket has 1, 2 and 3+", check_q2),
    "q3_leverage_counts": ("contains Two-Strike and RISP", check_q3),
    "q4_catcher_framing": ("several years, called_strike_pct in [0, 100]", check_q4),
    "q5_batspeed_trends": ("bat_speed_pctile in [0, 100]", check_q5),
    "q6_pitcher_lookup": ("only Alcantara, Sandy with avg_velo_mph in [75, 105]", check_q6),
}


def test_queries(report: Report, engines: dict, sql_dir: Path) -> None:
    print("\n[2] Query correctness & cross-engine parity")
    for query_id in bench.QUERIES:
        results = {}
        for name, conn in engines.items():

            def executes(name=name, conn=conn):
                results[name] = bench.execute(conn, bench.load_sql(sql_dir, "queries", query_id))
                require(len(results[name].rows) > 0, "query returned no rows")

            report.check(f"{query_id}: {name} returns rows", executes)

        for left, right in (
            ("sqlite_raw", "sqlite_indexed"),
            ("sqlite_raw", "duckdb_parquet"),
            ("sqlite_indexed", "duckdb_parquet"),
        ):

            def parity(left=left, right=right):
                bench.assert_parity(query_id, left, results[left], right, results[right])

            report.check(f"{query_id}: parity {left} vs {right}", parity)

        label, baseball_check = BASEBALL_CHECKS[query_id]
        report.check(f"{query_id}: {label}", lambda: baseball_check(results["sqlite_indexed"]))


def plan_details(conn, sql_dir: Path, folder: str, name: str) -> str:
    nodes = bench.sqlite_plan(conn, bench.load_sql(sql_dir, folder, name))
    return "\n".join(node.detail for node in nodes)


def require_no_window_sort(conn, sql_dir: Path, query_id: str) -> None:
    # SQLite sorts window input inside a nested co-routine, so a root-level
    # ORDER BY sort is the final presentation sort rather than a window sort.
    nodes = bench.sqlite_plan(conn, bench.load_sql(sql_dir, "queries", query_id))
    sorts = [
        node.detail
        for node in nodes
        if node.parent_id != 0 and re.match(r"USE TEMP B-TREE FOR .*ORDER BY", node.detail)
    ]
    require(not sorts, f"window sort found:\n{bench.format_sqlite_plan(nodes)}")


def test_plans(report: Report, conn, sql_dir: Path) -> None:
    print("\n[3] Index & optimization plans")

    def indexes_exist():
        found = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
        missing = sorted(EXPECTED_INDEXES - found)
        require(not missing, f"missing indexes: {missing}")

    report.check("sqlite_indexed: all 7 secondary indexes exist", indexes_exist)

    for query_id in bench.QUERIES:

        def uses_fact_index():
            plan = plan_details(conn, sql_dir, "queries", query_id)
            require(
                re.search(r"USING (COVERING )?INDEX idx_fact_", plan) is not None,
                f"no fact_pitches index in plan:\n{plan}",
            )

        report.check(f"{query_id}: plan uses a fact_pitches index", uses_fact_index)

    for query_id, index in (
        ("q4_catcher_framing", "idx_fact_framing_taken"),
        ("q5_batspeed_trends", "idx_fact_batspeed"),
    ):

        def uses_named_index():
            plan = plan_details(conn, sql_dir, "queries", query_id)
            require(
                re.search(rf"USING (COVERING )?INDEX {index}\b", plan) is not None,
                f"{index} not used:\n{plan}",
            )

        report.check(f"{query_id}: plan uses {index}", uses_named_index)

    for query_id in ("q1_pitch_sequencing", "q2_fatigue_tto"):
        report.check(
            f"{query_id}: no temp b-tree for window sorting",
            lambda: require_no_window_sort(conn, sql_dir, query_id),
        )

    def seeks_pitcher(folder: str, name: str):
        plan = plan_details(conn, sql_dir, folder, name)
        require(PITCHER_LOOKUP_RE.search(plan) is not None, f"covering index search missing:\n{plan}")
        require(FACT_SCAN_RE.search(plan) is None, f"full scan present:\n{plan}")

    def bad_scans():
        plan = plan_details(conn, sql_dir, "antipatterns", "ap1_bad_non_sargable")
        require("SCAN fact_pitches" in plan, f"expected a full scan:\n{plan}")

    report.check("q6_pitcher_lookup: covering index search", lambda: seeks_pitcher("queries", "q6_pitcher_lookup"))
    report.check("ap1_bad_non_sargable: scans fact_pitches", bad_scans)
    report.check(
        "ap1_good_sargable: covering index search",
        lambda: seeks_pitcher("antipatterns", "ap1_good_sargable"),
    )

    for pair_id, (_, bad_name, good_name) in bench.ANTIPATTERNS.items():

        def same_rows():
            bad = bench.execute(conn, bench.load_sql(sql_dir, "antipatterns", bad_name))
            good = bench.execute(conn, bench.load_sql(sql_dir, "antipatterns", good_name))
            require(len(good.rows) > 0, "pair returned no rows")
            bench.assert_parity(pair_id, bad_name, bad, good_name, good)

        report.check(f"{pair_id}: bad and good return identical rows", same_rows)


def test_results(report: Report, results_dir: Path, mode: str) -> None:
    print("\n[4] Benchmark result artifacts")

    def read_rows(filename: str) -> list[dict]:
        with (results_dir / filename).open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        require(bool(rows), f"{filename} has no data rows")
        return rows

    def check_summary(filename: str, key: str, expected):
        rows = read_rows(filename)
        ids = [row[key] for row in rows]
        require(ids == list(expected), f"expected {key} {list(expected)}, found {ids}")
        failed = [row[key] for row in rows if row["parity_ok"].lower() != "true"]
        require(not failed, f"parity_ok is not true for {failed}")

    def check_markdown():
        text = (results_dir / "query_plans.md").read_text(encoding="utf-8")
        require(bool(text.strip()), "query_plans.md is empty")
        require(f"- Mode: `{mode}`;" in text, f"query_plans.md mode mismatch (expected {mode!r})")

    report.check(
        "benchmark_summary.csv: complete and parity_ok",
        lambda: check_summary("benchmark_summary.csv", "query_id", bench.QUERIES),
    )
    report.check(
        "antipattern_summary.csv: complete and parity_ok",
        lambda: check_summary("antipattern_summary.csv", "pair_id", bench.ANTIPATTERNS),
    )
    report.check("query_plans.md: non-empty", check_markdown)
    for query_id in bench.QUERIES:
        report.check(f"{query_id}.csv: non-empty", lambda: read_rows(f"{query_id}.csv"))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--mode", choices=("sample", "full"), default="sample")
    parser.add_argument("--data-dir", help="defaults to data/sample or data/full, by --mode")
    parser.add_argument("--sql-dir", default="sql")
    parser.add_argument("--results-dir", help="defaults to results (full) or results_sample (sample)")
    parser.add_argument("--check-results", action="store_true", help="also verify benchmark artifacts")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    # Failure messages can contain player names the console code page lacks.
    sys.stdout.reconfigure(errors="backslashreplace")
    data_dir = bench.resolve_path(args.data_dir) if args.data_dir else bench.default_data_dir(args.mode)
    sql_dir = bench.resolve_path(args.sql_dir)

    report = Report()
    engines = bench.open_engines(data_dir)
    try:
        test_schema(report, engines, args.mode)
        test_queries(report, engines, sql_dir)
        test_plans(report, engines["sqlite_indexed"], sql_dir)
    finally:
        for conn in engines.values():
            conn.close()
    if args.check_results:
        results_dir = bench.resolve_path(args.results_dir) if args.results_dir else PROJECT_ROOT / (
            "results" if args.mode == "full" else "results_sample"
        )
        test_results(report, results_dir, args.mode)

    print(f"\n{report.passed} passed, {report.failed} failed")
    if report.failed:
        return 1
    print("SQL_WAREHOUSE_TESTS_OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
