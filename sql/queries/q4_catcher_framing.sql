-- Q4: Top 15 catchers per season by shadow-zone called strikes above league average.
-- The 1e-9 nudge keeps exact decimal ties from rounding differently in SQLite and DuckDB.
WITH shadow AS (
    SELECT
        game_year,
        catcher_id,
        CASE WHEN description = 'called_strike' THEN 1 ELSE 0 END AS is_called_strike
    FROM fact_pitches
    WHERE description IN ('called_strike', 'ball')
      AND game_year BETWEEN 2024 AND 2026
      AND plate_x IS NOT NULL
      AND plate_z IS NOT NULL
      AND sz_top IS NOT NULL
      AND sz_bot IS NOT NULL
      AND ABS(plate_x) <= 1.11
      AND plate_z BETWEEN sz_bot - 0.28 AND sz_top + 0.28
      AND NOT (ABS(plate_x) <= 0.56
               AND plate_z BETWEEN sz_bot + 0.28 AND sz_top - 0.28)
),
league AS (
    SELECT
        game_year,
        100.0 * SUM(is_called_strike) / NULLIF(COUNT(*), 0) AS league_cs_pct
    FROM shadow
    GROUP BY game_year
),
catcher_season AS (
    SELECT
        game_year,
        catcher_id,
        COUNT(*) AS n_shadow_pitches,
        100.0 * SUM(is_called_strike) / NULLIF(COUNT(*), 0) AS cs_pct
    FROM shadow
    WHERE catcher_id IS NOT NULL
    GROUP BY game_year, catcher_id
    HAVING COUNT(*) >= 50
),
scored AS (
    SELECT
        c.game_year,
        c.catcher_id,
        c.n_shadow_pitches,
        ROUND(c.cs_pct + 1e-9, 4) AS called_strike_pct,
        ROUND(c.cs_pct - l.league_cs_pct + 1e-9, 4) AS csaa_pct_pts
    FROM catcher_season AS c
    JOIN league AS l ON l.game_year = c.game_year
),
ranked AS (
    SELECT
        game_year,
        catcher_id,
        n_shadow_pitches,
        called_strike_pct,
        csaa_pct_pts,
        ROW_NUMBER() OVER (
            PARTITION BY game_year
            ORDER BY csaa_pct_pts DESC, catcher_id ASC
        ) AS year_rank
    FROM scored
)
SELECT
    game_year,
    year_rank,
    catcher_id,
    n_shadow_pitches,
    called_strike_pct,
    csaa_pct_pts
FROM ranked
WHERE year_rank <= 15
ORDER BY game_year DESC, year_rank ASC;
