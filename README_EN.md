**Language:** [한국어](README.md) | **English**

# ⚾ Statcast SQL Warehouse: 2.12M-Pitch Baseball Tracking Warehouse & Query Optimization Benchmark

> A star-schema pitch-by-pitch SQL warehouse and query optimization benchmark built on **2,123,954 MLB Statcast regular-season pitches (2024–2026, 7,231 games, 2,074 players)**. *(Source windows: `2024-04-01`–`09-30` with 2,374 games, `2025-03-27`–`09-28` with 2,428 games, and `2026-03-25`–`09-27` with 2,429 games; early March international/opening games outside those dates are excluded.)*
> Evaluates **6 real Baseball R&D analytical SQL workloads** and **2 classic SQL anti-pattern rewrites** across three storage engines—**SQLite (unindexed row-store)**, **SQLite (composite/partial covering B-tree indexes + `ANALYZE`)**, and **DuckDB over Hive-partitioned Parquet (columnar OLAP)**—with automated cross-engine numerical parity and execution-plan verification.

## At a Glance (2.12M Pitches · Median of 5 Timed Runs)

| Query | Workload Pattern | SQLite Raw | SQLite Indexed | Index Speedup | DuckDB Parquet | DuckDB vs Raw | DuckDB vs Indexed |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| **Q1** Pitch Sequencing (2026) | `LAG()` + Pre-Aggregate Before Join | 3,615.4 ms | 2,084.2 ms | **1.73×** | **116.9 ms** | **30.9×** | 17.8× |
| **Q2** In-Game Fatigue & TTO (2026) | `ROW_NUMBER()` + Baseline CTE Join | 2,355.1 ms | 1,637.4 ms | **1.44×** | **81.8 ms** | **28.8×** | 20.0× |
| **Q3** Leverage & Count States (2026) | Conditional Agg + Covering Index | 1,562.6 ms | 892.7 ms | **1.75×** | **30.2 ms** | **51.7×** | 29.6× |
| **Q4** Catcher Shadow Framing (2024–2026) | 3-Year Shadow Zone + Partial Index | 1,964.4 ms | 456.2 ms | **4.31×** | **57.5 ms** | **34.2×** | 7.9× |
| **Q5** Bat Speed & Batted-Ball Quality (2024–2026) | `PERCENT_RANK()` + `LAG()` + Partial Index | 1,591.0 ms | 269.1 ms | **5.91×** | **35.2 ms** | **45.2×** | 7.7× |
| **Q6** Single-Pitcher Lookup (OLTP) | Multi-Join Selective Point Lookup | 501.3 ms | **4.52 ms** | **111.0×** | 18.2 ms | 27.5× | **0.25× (SQLite 4.0× faster)** |

### SQL Anti-Pattern vs. Optimized Rewrite (Indexed SQLite · 2.12M Pitches)

| Pair | Anti-Pattern (Bad) | Optimized Rewrite (Good) | Bad | Good | Speedup |
| --- | --- | --- | ---: | ---: | ---: |
| **AP1** | Non-SARGable `SUBSTR(game_date,1,4)='2026' AND pitcher_id+0=645261` (full index scan) | SARGable `pitcher_id=645261 AND game_year=2026` (B-tree seek) | 256.5 ms | **1.17 ms** | **219.5×** |
| **AP2** | Correlated scalar subqueries per pitch in `SELECT` & `WHERE` | Single-pass CTE with `AVG(release_speed) OVER (PARTITION BY game_pk)` | 14.97 ms | **1.46 ms** | **10.26×** |

### Storage Footprint & Row-Store vs. Column-Store Tradeoff (2,123,954 Rows)

| Storage Format | Disk Size | vs. Raw CSV | Architectural Takeaway |
| --- | ---: | ---: | --- |
| Raw Statcast CSVs (3 seasons, 119 cols) | 1,318.5 MB | 1.00× | Uncompressed text requiring full parsing per scan |
| SQLite Raw (52-col star schema, PK only) | 564.1 MB | 0.43× | Compact row-store, but non-PK filters scan all 2.12M rows |
| SQLite Indexed (+7 composite/partial indexes) | 1,160.6 MB | 0.88× | 2.06× storage overhead buys **4.52 ms** selective point lookups (4.0× faster than DuckDB) |
| **DuckDB Hive-Partitioned Parquet** | **100.9 MB** | **0.08× (13.1× smaller)** | Partition pruning (`Scanning Files: 1/3`), columnar projection pushdown, and 8-thread vectorized execution beat indexed SQLite **8×–30×** on full-league scans |

## Architecture

```mermaid
flowchart TD
    RAW["2024–2026 Statcast CSVs + player_bio.csv<br/>2,123,954 pitches · 119 cols · 1.32 GB"] --> ETL["scripts/01_build_warehouse.py<br/>DuckDB Star-Schema ETL"]
    ETL --> RAWDB["SQLite Raw (PK Only)<br/>warehouse_raw.sqlite · 564 MB"]
    ETL --> IDXDB["SQLite Indexed (7 Indexes + ANALYZE)<br/>warehouse_indexed.sqlite · 1,161 MB"]
    ETL --> PQ["Hive-Partitioned Parquet<br/>game_year=2024/2025/2026 · 101 MB"]
    RAWDB --> BENCH["scripts/02_run_benchmarks.py<br/>6 Queries + 2 Anti-Patterns · Parity Check"]
    IDXDB --> BENCH
    PQ --> BENCH
    BENCH --> RES["results/benchmark_summary.csv<br/>results/query_plans.md · q1~q6.csv"]
    BENCH --> TEST["tests/test_sql_warehouse.py<br/>125 Full / 116 Sample Automated Checks"]
```

## Real Query-Optimizer Findings Diagnosed & Fixed

Detailed execution plans (`EXPLAIN QUERY PLAN` / DuckDB `EXPLAIN`) are preserved in `results/query_plans.md` and explained in [SQL Optimization Guide (Korean)](docs/SQL_OPTIMIZATION_GUIDE.md).

1. **Diagnosing & Fixing a 4× Indexed+`ANALYZE` Regression in Q1 (13,504 ms → 2,084 ms, 6.5× recovery)**:
   - Joining 716k `LAG()` rows directly to 18-row `dim_pitch_types` caused SQLite (in the indexed + `ANALYZE` database) to place the 18-row table on the outer loop and materialize a 716k-row `AUTOMATIC PARTIAL COVERING INDEX` over the CTE—regressing to 13.50s versus 3.39s on the unindexed database.
   - Rewriting Q1 with **pre-aggregation before dimension join** (`GROUP BY prev_pitch_type, pitch_type` collapses 716k rows to ~250 pairs prior to joining `dim_pitch_types`) cut indexed SQLite runtime to **2.08s** (1.73× faster than raw) with identical outputs across all engines.
2. **Eliminating Nested Window Sorting in Q2**:
   - Replacing a second full-partition window pass (`AVG(...) OVER (PARTITION BY game_pk, pitcher_id)`) with a filtered first-15-pitch baseline CTE (`GROUP BY game_pk, pitcher_id`) + Bloom-filter join removed SQLite's nested `USE TEMP B-TREE FOR ORDER BY` and reduced runtime by ~25%.
3. **Partial Covering Indexes for Sparse / Selective Workloads (Q4 & Q5)**:
   - Indexing only taken pitches (`WHERE description IN ('called_strike', 'ball')`) for Q4 and only tracked swings (`WHERE bat_speed IS NOT NULL`, including `description` so `hard_hit_pct` and `avg_xwobacon` strictly filter `hit_into_play` balls in play rather than fouls) for Q5 cut index footprint roughly in half while delivering **4.31×** and **5.91×** SQLite speedups.

## Quick Start

A committed **26,845-pitch real-game sample** (`data/sample_pitches.csv`) lets anyone build both engines and run all 116 automated verification checks without downloading the 1.32 GB raw CSVs:

```bash
pip install -r requirements.txt

# 1) Build sample warehouse (26,845 real intact-game pitches) and run 116 automated tests
python scripts/01_build_warehouse.py --mode sample
python tests/test_sql_warehouse.py --mode sample

# 2) Reproduce full 2.12M-pitch warehouse, 5-run benchmarks, and 125 full tests
python scripts/01_build_warehouse.py --mode full --raw-dir /path/to/statcast_csvs
python scripts/02_run_benchmarks.py --mode full --runs 5 --warmup 1
python tests/test_sql_warehouse.py --mode full --check-results
```

## Verification Coverage (`tests/test_sql_warehouse.py`)

- **125/125 checks pass on full 2.12M dataset** (`--mode full --check-results`); **116/116 checks pass on sample dataset** (`--mode sample`).
- Verifies exact row counts (`2,123,954`), zero duplicate composite PKs `(game_pk, at_bat_number, pitch_number)`, full star-schema FK integrity, physical Statcast range bounds, cell-by-cell numerical parity (`<= 1e-3`) across all three engines, covering/partial index usage in `EXPLAIN QUERY PLAN`, absence of nested window temp B-trees on Q1/Q2, and SARGable vs. non-SARGable plan behavior.
