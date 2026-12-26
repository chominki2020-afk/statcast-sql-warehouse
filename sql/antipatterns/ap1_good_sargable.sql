-- AP1 (good): bare column equality seeks directly into idx_fact_pitcher_lookup.
-- The 1e-9 nudge keeps exact decimal ties from rounding differently in SQLite and DuckDB.
SELECT
    pitch_type,
    COUNT(*) AS n_pitches,
    ROUND(AVG(release_speed) + 1e-9, 4) AS avg_velo_mph,
    ROUND(AVG(release_spin_rate) + 1e-9, 4) AS avg_spin_rpm,
    ROUND(100.0 * SUM(is_whiff) / NULLIF(SUM(is_swing), 0) + 1e-9, 4) AS whiff_pct,
    ROUND(100.0 * AVG(delta_pitcher_run_exp) + 1e-9, 4) AS run_value_per_100
FROM fact_pitches
WHERE pitcher_id = 645261
  AND game_year = 2026
  AND pitch_type IS NOT NULL
GROUP BY pitch_type
ORDER BY n_pitches DESC, pitch_type ASC;
