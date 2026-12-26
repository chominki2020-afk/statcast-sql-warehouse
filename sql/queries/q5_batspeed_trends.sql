-- Q5: Top 20 batters per season by average bat speed, with percentile and YoY change.
-- Ranking uses the rounded average so engine-specific float noise cannot reorder ties.
-- Hard-Hit% and avg_xwobacon are restricted to batted balls in play (description = 'hit_into_play')
-- so foul-ball exit velocities never contaminate batted-ball metrics.
-- The 1e-9 nudge keeps exact decimal ties from rounding differently in SQLite and DuckDB.
WITH batter_season AS (
    SELECT
        game_year,
        batter_id,
        COUNT(*) AS n_swings,
        ROUND(AVG(bat_speed) + 1e-9, 4) AS avg_bat_speed_mph,
        ROUND(AVG(swing_length) + 1e-9, 4) AS avg_swing_length_ft,
        ROUND(
            100.0 * SUM(CASE WHEN description = 'hit_into_play' AND launch_speed >= 95.0 THEN 1 ELSE 0 END)
            / NULLIF(SUM(CASE WHEN description = 'hit_into_play' AND launch_speed IS NOT NULL THEN 1 ELSE 0 END), 0)
            + 1e-9,
            4
        ) AS hard_hit_pct,
        ROUND(AVG(CASE WHEN description = 'hit_into_play' THEN estimated_woba END) + 1e-9, 4) AS avg_xwobacon
    FROM fact_pitches
    WHERE bat_speed IS NOT NULL
      AND game_year BETWEEN 2024 AND 2026
    GROUP BY game_year, batter_id
    HAVING COUNT(*) >= 40
),
trended AS (
    SELECT
        game_year,
        batter_id,
        n_swings,
        avg_bat_speed_mph,
        avg_swing_length_ft,
        hard_hit_pct,
        avg_xwobacon,
        ROUND(100.0 * PERCENT_RANK() OVER (
            PARTITION BY game_year ORDER BY avg_bat_speed_mph ASC
        ) + 1e-9, 1) AS bat_speed_pctile,
        -- A batter who missed a season has no year-over-year value.
        CASE WHEN LAG(game_year) OVER (PARTITION BY batter_id ORDER BY game_year)
                  = game_year - 1
             THEN ROUND(avg_bat_speed_mph - LAG(avg_bat_speed_mph) OVER (
                      PARTITION BY batter_id ORDER BY game_year), 4)
        END AS yoy_bat_speed_delta,
        ROW_NUMBER() OVER (
            PARTITION BY game_year
            ORDER BY avg_bat_speed_mph DESC, batter_id ASC
        ) AS year_rank
    FROM batter_season
)
SELECT
    game_year,
    year_rank,
    batter_id,
    n_swings,
    avg_bat_speed_mph,
    bat_speed_pctile,
    yoy_bat_speed_delta,
    avg_swing_length_ft,
    hard_hit_pct,
    avg_xwobacon
FROM trended
WHERE year_rank <= 20
ORDER BY game_year DESC, year_rank ASC;
