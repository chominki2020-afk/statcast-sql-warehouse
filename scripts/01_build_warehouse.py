"""Build the Statcast warehouse: Hive-partitioned Parquet plus raw and indexed SQLite."""

import argparse
import json
import shutil
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import duckdb
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_SQL = ROOT / "sql" / "schema.sql"
INDEXES_SQL = ROOT / "sql" / "indexes.sql"
SAMPLE_PITCHES = ROOT / "data" / "sample_pitches.csv"
SAMPLE_BIO = ROOT / "data" / "sample_player_bio.csv"

FULL_FILES = (
    "statcast_2024-04-01_2024-09-30.csv",
    "statcast_2025-03-27_2025-09-28.csv",
    "statcast_2026-03-25_2026-09-27.csv",
)
SAMPLE_TEAM = "MIA"
SAMPLE_GAMES_PER_SEASON = 20
SAMPLE_PITCHER_ID = 645261
SAMPLE_PITCHER_YEAR = 2026

CHUNK_ROWS = 50_000
DIM_TABLES = ("dim_games", "dim_players", "dim_pitch_types")
TABLES = DIM_TABLES + ("fact_pitches",)

SWINGS = (
    "swinging_strike", "swinging_strike_blocked", "foul", "foul_tip", "hit_into_play",
    "foul_bunt", "missed_bunt", "bunt_foul_tip", "swinging_pitchout",
)
WHIFFS = (
    "swinging_strike", "swinging_strike_blocked", "foul_tip", "missed_bunt",
    "bunt_foul_tip", "swinging_pitchout",
)

# (warehouse column, DuckDB type, raw Statcast column), in fact_pitches order.
FACT_SOURCE = (
    ("game_pk", "INTEGER", "game_pk"),
    ("at_bat_number", "INTEGER", "at_bat_number"),
    ("pitch_number", "INTEGER", "pitch_number"),
    ("game_date", "VARCHAR", "game_date"),
    ("game_year", "INTEGER", "game_year"),
    ("pitcher_id", "INTEGER", "pitcher"),
    ("batter_id", "INTEGER", "batter"),
    ("catcher_id", "INTEGER", "fielder_2"),
    ("inning", "INTEGER", "inning"),
    ("inning_topbot", "VARCHAR", "inning_topbot"),
    ("outs_when_up", "INTEGER", "outs_when_up"),
    ("balls", "INTEGER", "balls"),
    ("strikes", "INTEGER", "strikes"),
    ("on_1b", "FLAG", "on_1b"),
    ("on_2b", "FLAG", "on_2b"),
    ("on_3b", "FLAG", "on_3b"),
    ("stand", "VARCHAR", "stand"),
    ("p_throws", "VARCHAR", "p_throws"),
    ("pitch_type", "VARCHAR", "pitch_type"),
    ("release_speed", "DOUBLE", "release_speed"),
    ("release_spin_rate", "DOUBLE", "release_spin_rate"),
    ("release_extension", "DOUBLE", "release_extension"),
    ("release_pos_x", "DOUBLE", "release_pos_x"),
    ("release_pos_z", "DOUBLE", "release_pos_z"),
    ("pfx_x", "DOUBLE", "pfx_x"),
    ("pfx_z", "DOUBLE", "pfx_z"),
    ("api_break_x_arm", "DOUBLE", "api_break_x_arm"),
    ("plate_x", "DOUBLE", "plate_x"),
    ("plate_z", "DOUBLE", "plate_z"),
    ("sz_top", "DOUBLE", "sz_top"),
    ("sz_bot", "DOUBLE", "sz_bot"),
    ("zone", "INTEGER", "zone"),
    ("arm_angle", "DOUBLE", "arm_angle"),
    ("description", "VARCHAR", "description"),
    ("events", "VARCHAR", "events"),
    ("pitch_result_type", "VARCHAR", "type"),
    ("bb_type", "VARCHAR", "bb_type"),
    ("launch_speed", "DOUBLE", "launch_speed"),
    ("launch_angle", "DOUBLE", "launch_angle"),
    ("estimated_woba", "DOUBLE", "estimated_woba_using_speedangle"),
    ("woba_value", "DOUBLE", "woba_value"),
    ("woba_denom", "INTEGER", "woba_denom"),
    ("delta_run_exp", "DOUBLE", "delta_run_exp"),
    ("delta_pitcher_run_exp", "DOUBLE", "delta_pitcher_run_exp"),
    ("delta_home_win_exp", "DOUBLE", "delta_home_win_exp"),
    ("bat_speed", "DOUBLE", "bat_speed"),
    ("swing_length", "DOUBLE", "swing_length"),
    ("n_thruorder_pitcher", "INTEGER", "n_thruorder_pitcher"),
    ("pitcher_days_since_prev_game", "INTEGER", "pitcher_days_since_prev_game"),
    ("bat_score_diff", "INTEGER", "bat_score_diff"),
)
FACT_COLUMNS = tuple(name for name, _, _ in FACT_SOURCE) + ("is_swing", "is_whiff")

DIM_ONLY_COLUMNS = ("game_type", "home_team", "away_team", "player_name", "pitch_name")
RAW_COLUMNS = tuple(raw for _, _, raw in FACT_SOURCE) + DIM_ONLY_COLUMNS


def sql_str(value):
    return "'" + str(value).replace("'", "''") + "'"


def sql_list(values):
    return ", ".join(sql_str(v) for v in values)


def fact_expression(name, kind, raw):
    if kind == "FLAG":
        return f"CASE WHEN {raw} IS NOT NULL THEN 1 ELSE 0 END AS {name}"
    return f"CAST({raw} AS {kind}) AS {name}"


def create_raw_view(con, pitch_files):
    columns = ", ".join(f"NULLIF({c}, '') AS {c}" for c in RAW_COLUMNS)
    files = ", ".join(sql_str(p.as_posix()) for p in pitch_files)
    con.execute(f"""
        CREATE VIEW raw_pitches AS
        SELECT {columns}
        FROM read_csv([{files}], header = true, all_varchar = true,
                      delim = ',', quote = '"', escape = '"')
    """)


def read_bio(path):
    return pd.read_csv(path, dtype=str, encoding="utf-8-sig")


def create_star_schema(con, bio):
    expressions = [fact_expression(*spec) for spec in FACT_SOURCE]
    expressions += [
        f"CASE WHEN description IN ({sql_list(SWINGS)}) THEN 1 ELSE 0 END AS is_swing",
        f"CASE WHEN description IN ({sql_list(WHIFFS)}) THEN 1 ELSE 0 END AS is_whiff",
    ]
    con.execute(f"""
        CREATE TABLE staging AS
        SELECT {', '.join(expressions)}, {', '.join(DIM_ONLY_COLUMNS)}
        FROM raw_pitches
    """)
    con.execute("""
        CREATE TABLE dim_games AS
        SELECT DISTINCT game_pk, game_date, game_year, game_type, home_team, away_team
        FROM staging
        ORDER BY game_pk
    """)
    con.execute("""
        CREATE TABLE dim_pitch_types AS
        SELECT
            pitch_type,
            COALESCE(MAX(pitch_name), pitch_type) AS pitch_name,
            CASE WHEN pitch_type IN ('FF', 'SI', 'FC') THEN 'Fastball'
                 WHEN pitch_type IN ('SL', 'ST', 'CU', 'KC', 'SV', 'CS') THEN 'Breaking'
                 WHEN pitch_type IN ('CH', 'FS', 'FO', 'SC', 'KN', 'EP') THEN 'Offspeed'
                 ELSE 'Other' END AS pitch_group
        FROM staging
        WHERE pitch_type IS NOT NULL
        GROUP BY pitch_type
        ORDER BY pitch_type
    """)
    con.register("bio", bio)
    con.execute("""
        CREATE TABLE dim_players AS
        WITH roles AS (
            SELECT pitcher_id AS player_id, 1 AS p, 0 AS b, 0 AS c FROM staging
            UNION ALL
            SELECT batter_id, 0, 1, 0 FROM staging
            UNION ALL
            SELECT catcher_id, 0, 0, 1 FROM staging WHERE catcher_id IS NOT NULL
        ),
        players AS (
            SELECT player_id, MAX(p) AS is_pitcher, MAX(b) AS is_batter, MAX(c) AS is_catcher
            FROM roles
            GROUP BY player_id
        ),
        -- Statcast player_name is always the pitcher's name.
        statcast_names AS (
            SELECT pitcher_id AS player_id, MAX(player_name) AS player_name
            FROM staging
            GROUP BY pitcher_id
        )
        SELECT
            pl.player_id,
            COALESCE(n.player_name, b.name) AS player_name,
            b.throws,
            CAST(b.height_in AS DOUBLE) AS height_in,
            CAST(b.weight_lb AS DOUBLE) AS weight_lb,
            b.birth_date,
            pl.is_pitcher,
            pl.is_batter,
            pl.is_catcher
        FROM players AS pl
        LEFT JOIN statcast_names AS n ON n.player_id = pl.player_id
        LEFT JOIN bio AS b ON CAST(b.pitcher AS INTEGER) = pl.player_id
        ORDER BY pl.player_id
    """)


def fact_partition(parquet_dir, year):
    return parquet_dir / "fact_pitches" / f"game_year={year}" / "data_0.parquet"


def write_parquet(con, parquet_dir, years):
    # A rebuild must not leave partitions from an earlier input behind.
    if (parquet_dir / "fact_pitches").exists():
        shutil.rmtree(parquet_dir / "fact_pitches")
    parquet_dir.mkdir(parents=True, exist_ok=True)
    for table in DIM_TABLES:
        target = sql_str((parquet_dir / f"{table}.parquet").as_posix())
        con.execute(f"COPY {table} TO {target} (FORMAT parquet)")
    # The partition value lives in the directory name, per the Hive convention.
    columns = ", ".join(c for c in FACT_COLUMNS if c != "game_year")
    for year in years:
        path = fact_partition(parquet_dir, year)
        path.parent.mkdir(parents=True)
        con.execute(f"""
            COPY (SELECT {columns} FROM staging WHERE game_year = {year}
                  ORDER BY game_pk, at_bat_number, pitch_number)
            TO {sql_str(path.as_posix())} (FORMAT parquet)
        """)


@contextmanager
def bulk_sqlite(path):
    db = sqlite3.connect(path, isolation_level=None)
    try:
        db.execute("PRAGMA synchronous = OFF")
        db.execute("PRAGMA journal_mode = OFF")
        db.execute("PRAGMA temp_store = MEMORY")
        yield db
        db.execute("PRAGMA temp_store = DEFAULT")
        db.execute("PRAGMA journal_mode = DELETE")
        db.execute("PRAGMA synchronous = FULL")
    finally:
        db.close()


def stream_into_sqlite(con, db, table, columns, query):
    placeholders = ", ".join("?" * len(columns))
    insert = f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders})"
    result = con.execute(query)
    while rows := result.fetchmany(CHUNK_ROWS):
        db.executemany(insert, rows)


def load_sqlite(con, path, parquet_dir, years):
    with bulk_sqlite(path) as db:
        db.executescript(SCHEMA_SQL.read_text(encoding="utf-8"))
        db.execute("BEGIN")
        for table in DIM_TABLES:
            columns = [row[1] for row in db.execute(f"PRAGMA table_info({table})")]
            stream_into_sqlite(
                con, db, table, columns, f"SELECT {', '.join(columns)} FROM {table}"
            )
        for year in years:
            source = sql_str(fact_partition(parquet_dir, year).as_posix())
            stream_into_sqlite(
                con, db, "fact_pitches", FACT_COLUMNS,
                f"SELECT {', '.join(FACT_COLUMNS)} "
                f"FROM read_parquet({source}, hive_partitioning = true)",
            )
        db.execute("COMMIT")


def index_sqlite(path):
    with bulk_sqlite(path) as db:
        db.executescript(INDEXES_SQL.read_text(encoding="utf-8"))


def sqlite_counts(path):
    db = sqlite3.connect(path)
    try:
        return {t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES}
    finally:
        db.close()


def parquet_counts(con, parquet_dir):
    paths = {t: parquet_dir / f"{t}.parquet" for t in DIM_TABLES}
    paths["fact_pitches"] = parquet_dir / "fact_pitches" / "*" / "*.parquet"
    return {
        t: con.execute(f"SELECT COUNT(*) FROM read_parquet({sql_str(p.as_posix())})").fetchone()[0]
        for t, p in paths.items()
    }


def export_sample(con, bio):
    con.execute(f"""
        CREATE TABLE sample_games AS
        SELECT game_pk
        FROM (
            SELECT game_pk,
                   ROW_NUMBER() OVER (PARTITION BY game_year ORDER BY game_date, game_pk) AS rn
            FROM dim_games
            WHERE home_team = '{SAMPLE_TEAM}' OR away_team = '{SAMPLE_TEAM}'
        )
        WHERE rn <= {SAMPLE_GAMES_PER_SEASON}
        UNION
        SELECT game_pk
        FROM staging
        WHERE pitcher_id = {SAMPLE_PITCHER_ID} AND game_year = {SAMPLE_PITCHER_YEAR}
    """)
    SAMPLE_PITCHES.parent.mkdir(parents=True, exist_ok=True)
    con.execute(f"""
        COPY (
            SELECT {', '.join(RAW_COLUMNS)}
            FROM raw_pitches
            WHERE CAST(game_pk AS INTEGER) IN (SELECT game_pk FROM sample_games)
            ORDER BY game_date, CAST(game_pk AS INTEGER),
                     CAST(at_bat_number AS INTEGER), CAST(pitch_number AS INTEGER)
        ) TO {sql_str(SAMPLE_PITCHES.as_posix())} (FORMAT csv, HEADER)
    """)
    rows = con.execute("""
        SELECT DISTINCT pitcher_id, batter_id, catcher_id
        FROM staging
        WHERE game_pk IN (SELECT game_pk FROM sample_games)
    """).fetchall()
    player_ids = {str(player_id) for row in rows for player_id in row}
    bio[bio["pitcher"].isin(player_ids)].to_csv(
        SAMPLE_BIO, index=False, encoding="utf-8-sig", lineterminator="\n"
    )


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("full", "sample"), default="full")
    parser.add_argument("--raw-dir", type=Path, default=ROOT.parent,
                        help="folder with the season CSVs and player_bio.csv (full mode)")
    parser.add_argument("--out-dir", type=Path,
                        help="default: data/full or data/sample, by mode")
    parser.add_argument("--export-sample", action="store_true",
                        help="full mode only: also write the committed sample CSVs")
    args = parser.parse_args()
    if args.export_sample and args.mode != "full":
        parser.error("--export-sample requires --mode full")
    if args.out_dir is None:
        args.out_dir = ROOT / "data" / args.mode
    if args.mode == "full":
        args.pitch_files = [args.raw_dir / name for name in FULL_FILES]
        args.bio_file = args.raw_dir / "player_bio.csv"
    else:
        args.pitch_files = [SAMPLE_PITCHES]
        args.bio_file = SAMPLE_BIO
    missing = [str(p) for p in [*args.pitch_files, args.bio_file] if not p.is_file()]
    if missing:
        parser.error("missing input files: " + ", ".join(missing))
    return args


def main():
    args = parse_args()
    out_dir = args.out_dir
    parquet_dir = out_dir / "parquet"
    raw_db = out_dir / "warehouse_raw.sqlite"
    indexed_db = out_dir / "warehouse_indexed.sqlite"
    summary_path = out_dir / "build_summary.json"
    out_dir.mkdir(parents=True, exist_ok=True)
    for path in (summary_path, raw_db, indexed_db):
        path.unlink(missing_ok=True)

    timings = {}

    @contextmanager
    def timed(stage):
        start = time.perf_counter()
        yield
        timings[stage] = round(time.perf_counter() - start, 3)
        print(f"{stage}: {timings[stage]:.3f}s", flush=True)

    build_start = time.perf_counter()
    con = duckdb.connect()
    try:
        with timed("read_and_transform"):
            bio = read_bio(args.bio_file)
            create_raw_view(con, args.pitch_files)
            create_star_schema(con, bio)
        rows_by_year = dict(con.execute(
            "SELECT game_year, COUNT(*) FROM staging GROUP BY game_year ORDER BY game_year"
        ).fetchall())
        with timed("write_parquet"):
            write_parquet(con, parquet_dir, rows_by_year)
        with timed("load_sqlite_raw"):
            load_sqlite(con, raw_db, parquet_dir, rows_by_year)
        with timed("copy_sqlite"):
            shutil.copyfile(raw_db, indexed_db)
        with timed("create_indexes_and_analyze"):
            index_sqlite(indexed_db)
        if args.export_sample:
            with timed("export_sample"):
                export_sample(con, bio)
        timings["total"] = round(time.perf_counter() - build_start, 3)

        expected = {
            t: con.execute(
                f"SELECT COUNT(*) FROM {'staging' if t == 'fact_pitches' else t}"
            ).fetchone()[0]
            for t in TABLES
        }
        actual = {
            "parquet": parquet_counts(con, parquet_dir),
            "sqlite_raw": sqlite_counts(raw_db),
            "sqlite_indexed": sqlite_counts(indexed_db),
        }
    finally:
        con.close()
    for store, counts in actual.items():
        if counts != expected:
            raise RuntimeError(f"{store} row counts {counts} differ from source {expected}")

    fact_files = sorted((parquet_dir / "fact_pitches").glob("*/*.parquet"))
    dim_files = [parquet_dir / f"{t}.parquet" for t in DIM_TABLES]
    summary = {
        "mode": args.mode,
        "built_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source_files": [p.name for p in [*args.pitch_files, args.bio_file]],
        "versions": {"duckdb": duckdb.__version__, "sqlite": sqlite3.sqlite_version},
        "row_counts": expected,
        "fact_rows_by_year": rows_by_year,
        "timings_seconds": timings,
        "size_bytes": {
            "warehouse_raw.sqlite": raw_db.stat().st_size,
            "warehouse_indexed.sqlite": indexed_db.stat().st_size,
            "parquet_total": sum(p.stat().st_size for p in fact_files + dim_files),
            "parquet_files": {
                p.relative_to(parquet_dir).as_posix(): p.stat().st_size
                for p in fact_files + dim_files
            },
        },
    }
    summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"rows: {expected['fact_pitches']:,}  summary: {summary_path}")


if __name__ == "__main__":
    main()
