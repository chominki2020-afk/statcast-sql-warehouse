-- Q2: Fastball decay versus the pitcher's own first-15-pitch baseline, by times
-- through the order and in-game pitch count (2026).
-- Computing the first-15-pitch baseline via a filtered GROUP BY CTE avoids a second
-- full-partition window sort over all 2026 pitches in SQLite.
-- The 1e-9 nudge keeps exact decimal ties from rounding differently in SQLite and DuckDB.
WITH numbered AS (
    SELECT
        game_pk,
        pitcher_id,
        pitch_type,
        release_speed,
        pfx_z,
        arm_angle,
        n_thruorder_pitcher,
        delta_pitcher_run_exp,
        ROW_NUMBER() OVER (
            PARTITION BY game_pk, pitcher_id
            ORDER BY at_bat_number, pitch_number
        ) AS game_pitch_num
    FROM fact_pitches
    WHERE game_year = 2026
),
baseline AS (
    SELECT
        game_pk,
        pitcher_id,
        AVG(release_speed) AS base_velo,
        AVG(pfx_z * 12.0) AS base_ivb_in,
        AVG(arm_angle) AS base_arm_angle
    FROM numbered
    WHERE game_pitch_num <= 15
      AND pitch_type IN ('FF', 'SI', 'FC')
    GROUP BY game_pk, pitcher_id
),
bucketed AS (
    SELECT
        CASE WHEN n.n_thruorder_pitcher = 1 THEN '1'
             WHEN n.n_thruorder_pitcher = 2 THEN '2'
             ELSE '3+' END AS tto_bucket,
        CASE WHEN n.game_pitch_num <= 25  THEN '01-25'
             WHEN n.game_pitch_num <= 50  THEN '26-50'
             WHEN n.game_pitch_num <= 75  THEN '51-75'
             WHEN n.game_pitch_num <= 100 THEN '76-100'
             ELSE '101+' END AS pitch_bin,
        n.release_speed - b.base_velo AS velo_delta,
        n.pfx_z * 12.0 - b.base_ivb_in AS ivb_delta,
        n.arm_angle - b.base_arm_angle AS arm_angle_delta,
        n.delta_pitcher_run_exp
    FROM numbered AS n
    LEFT JOIN baseline AS b
      ON b.game_pk = n.game_pk
     AND b.pitcher_id = n.pitcher_id
    WHERE n.pitch_type IN ('FF', 'SI', 'FC')
      AND n.n_thruorder_pitcher IS NOT NULL
)
SELECT
    tto_bucket,
    pitch_bin,
    COUNT(*) AS n_pitches,
    ROUND(AVG(velo_delta) + 1e-9, 4) AS avg_velo_delta_mph,
    ROUND(AVG(ivb_delta) + 1e-9, 4) AS avg_ivb_delta_in,
    ROUND(AVG(arm_angle_delta) + 1e-9, 4) AS avg_arm_angle_delta_deg,
    ROUND(100.0 * AVG(delta_pitcher_run_exp) + 1e-9, 4) AS run_value_per_100
FROM bucketed
GROUP BY tto_bucket, pitch_bin
HAVING COUNT(*) >= 15
ORDER BY
    tto_bucket,
    CASE pitch_bin
        WHEN '01-25'  THEN 1
        WHEN '26-50'  THEN 2
        WHEN '51-75'  THEN 3
        WHEN '76-100' THEN 4
        ELSE 5
    END;
