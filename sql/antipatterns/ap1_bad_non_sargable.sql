-- AP1 (bad): expressions around indexed columns prevent an index seek, forcing a full scan.
-- The 1e-9 nudge keeps exact decimal ties from rounding differently in SQLite and DuckDB.
SELECT
    pitch_type,
    COUNT(*) AS n_pitches,
    ROUND(AVG(release_speed) + 1e-9, 4) AS avg_velo_mph,
    ROUND(AVG(release_spin_rate) + 1e-9, 4) AS avg_spin_rpm,
    ROUND(100.0 * SUM(is_whiff) / NULLIF(SUM(is_swing), 0) + 1e-9, 4) AS whiff_pct,
    ROUND(100.0 * AVG(delta_pitcher_run_exp) + 1e-9, 4) AS run_value_per_100
FROM fact_pitches
WHERE SUBSTR(game_date, 1, 4) = '2026'
  AND pitcher_id + 0 = 645261
  AND pitch_type IS NOT NULL
GROUP BY pitch_type
ORDER BY n_pitches DESC, pitch_type ASC;
