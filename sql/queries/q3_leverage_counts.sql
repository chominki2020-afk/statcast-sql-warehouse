-- Q3: Pitch-group results by count state and runners in scoring position (2026).
-- The 1e-9 nudge keeps exact decimal ties from rounding differently in SQLite and DuckDB.
WITH states AS (
    SELECT
        CASE WHEN strikes = 2 THEN 'Two-Strike'
             WHEN balls > strikes AND strikes < 2 THEN 'Hitter-Ahead'
             ELSE 'Even/First' END AS count_state,
        CASE WHEN on_2b = 1 OR on_3b = 1 THEN 'RISP' ELSE 'No-RISP' END AS runner_state,
        pitch_type,
        is_swing,
        is_whiff,
        delta_pitcher_run_exp
    FROM fact_pitches
    WHERE game_year = 2026
)
SELECT
    s.count_state,
    s.runner_state,
    pt.pitch_group,
    COUNT(*) AS n_pitches,
    ROUND(100.0 * SUM(s.is_swing) / NULLIF(COUNT(*), 0) + 1e-9, 4) AS swing_pct,
    ROUND(100.0 * SUM(s.is_whiff) / NULLIF(SUM(s.is_swing), 0) + 1e-9, 4) AS whiff_pct,
    ROUND(100.0 * AVG(s.delta_pitcher_run_exp) + 1e-9, 4) AS run_value_per_100
FROM states AS s
JOIN dim_pitch_types AS pt ON pt.pitch_type = s.pitch_type
GROUP BY s.count_state, s.runner_state, pt.pitch_group
HAVING COUNT(*) >= 20
ORDER BY s.count_state, s.runner_state, pt.pitch_group;
