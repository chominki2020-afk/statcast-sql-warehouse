-- AP2 (bad): the same-game fastball average is recomputed for every candidate pitch.
-- The gap is rounded before the 1.5 mph test so float noise cannot flip boundary pitches.
-- The 1e-9 nudge keeps exact decimal ties from rounding differently in SQLite and DuckDB.
SELECT
    f.game_date,
    f.game_pk,
    COUNT(*) AS n_slow_fastballs,
    ROUND((
        SELECT AVG(a.release_speed)
        FROM fact_pitches AS a
        WHERE a.game_pk = f.game_pk
          AND a.pitcher_id = f.pitcher_id
          AND a.pitch_type IN ('FF', 'SI')
    ) + 1e-9, 4) AS game_avg_velo_mph
FROM fact_pitches AS f
WHERE f.pitcher_id = 645261
  AND f.game_year = 2026
  AND f.pitch_type IN ('FF', 'SI')
  AND ROUND((
        SELECT AVG(b.release_speed)
        FROM fact_pitches AS b
        WHERE b.game_pk = f.game_pk
          AND b.pitcher_id = f.pitcher_id
          AND b.pitch_type IN ('FF', 'SI')
      ) - f.release_speed, 4) >= 1.5
GROUP BY f.game_date, f.game_pk, f.pitcher_id
ORDER BY f.game_date ASC, f.game_pk ASC;
