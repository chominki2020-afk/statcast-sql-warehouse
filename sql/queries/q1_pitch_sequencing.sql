-- Q1: How does the previous pitch's group change the result of the next pitch (2026)?
-- LAG runs before the pitch-type filter so only truly consecutive pitches are paired.
-- Pre-aggregating by (prev_pitch_type, pitch_type) before joining dim_pitch_types
-- collapses ~716k pitches to ~250 pairs and prevents SQLite ANALYZE from putting the
-- 18-row dimension table on the outer loop with an automatic transient index on the CTE.
-- The 1e-9 nudge keeps exact decimal ties from rounding differently in SQLite and DuckDB.
WITH sequenced AS (
    SELECT
        pitch_type,
        release_speed,
        release_pos_x,
        release_pos_z,
        is_swing,
        is_whiff,
        delta_pitcher_run_exp,
        LAG(pitch_type)    OVER w AS prev_pitch_type,
        LAG(release_speed) OVER w AS prev_speed,
        LAG(release_pos_x) OVER w AS prev_rel_x,
        LAG(release_pos_z) OVER w AS prev_rel_z
    FROM fact_pitches
    WHERE game_year = 2026
    WINDOW w AS (PARTITION BY game_pk, at_bat_number ORDER BY pitch_number)
),
pair_agg AS (
    SELECT
        prev_pitch_type,
        pitch_type,
        COUNT(*) AS n_transitions,
        SUM(is_whiff) AS sum_whiff,
        SUM(is_swing) AS sum_swing,
        SUM(release_speed - prev_speed) AS sum_velo_gap,
        COUNT(release_speed - prev_speed) AS cnt_velo_gap,
        SUM(ABS(release_pos_x - prev_rel_x) + ABS(release_pos_z - prev_rel_z)) AS sum_rel_manh,
        COUNT(ABS(release_pos_x - prev_rel_x) + ABS(release_pos_z - prev_rel_z)) AS cnt_rel_manh,
        SUM(delta_pitcher_run_exp) AS sum_dre,
        COUNT(delta_pitcher_run_exp) AS cnt_dre
    FROM sequenced
    WHERE pitch_type IS NOT NULL
      AND pitch_type NOT IN ('PO', 'UN')
      AND prev_pitch_type IS NOT NULL
      AND prev_pitch_type NOT IN ('PO', 'UN')
    GROUP BY prev_pitch_type, pitch_type
)
SELECT
    pt.pitch_group AS prev_pitch_group,
    ct.pitch_group AS curr_pitch_group,
    SUM(p.n_transitions) AS n_transitions,
    ROUND(100.0 * SUM(p.sum_whiff) / NULLIF(SUM(p.sum_swing), 0) + 1e-9, 4) AS whiff_pct,
    ROUND(1.0 * SUM(p.sum_velo_gap) / NULLIF(SUM(p.cnt_velo_gap), 0) + 1e-9, 4) AS avg_velo_gap_mph,
    ROUND(1.0 * SUM(p.sum_rel_manh) / NULLIF(SUM(p.cnt_rel_manh), 0) + 1e-9, 4) AS avg_rel_manhattan_ft,
    ROUND(100.0 * SUM(p.sum_dre) / NULLIF(SUM(p.cnt_dre), 0) + 1e-9, 4) AS run_value_per_100
FROM pair_agg AS p
JOIN dim_pitch_types AS pt ON pt.pitch_type = p.prev_pitch_type
JOIN dim_pitch_types AS ct ON ct.pitch_type = p.pitch_type
GROUP BY pt.pitch_group, ct.pitch_group
HAVING SUM(p.n_transitions) >= 30
ORDER BY n_transitions DESC, prev_pitch_group, curr_pitch_group;
