-- AP2 (good): one pass computes the same-game fastball average with a window.
-- The gap is rounded before the 1.5 mph test so float noise cannot flip boundary pitches.
-- The 1e-9 nudge keeps exact decimal ties from rounding differently in SQLite and DuckDB.
WITH fastballs AS (
    SELECT
        game_date,
        game_pk,
        release_speed,
        AVG(release_speed) OVER (PARTITION BY game_pk) AS game_avg_velo
    FROM fact_pitches
    WHERE pitcher_id = 645261
      AND game_year = 2026
      AND pitch_type IN ('FF', 'SI')
)
SELECT
    game_date,
    game_pk,
    COUNT(*) AS n_slow_fastballs,
    ROUND(MAX(game_avg_velo) + 1e-9, 4) AS game_avg_velo_mph
FROM fastballs
WHERE ROUND(game_avg_velo - release_speed, 4) >= 1.5
GROUP BY game_date, game_pk
ORDER BY game_date ASC, game_pk ASC;
