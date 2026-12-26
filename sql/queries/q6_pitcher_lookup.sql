-- Q6: Selective lookup: Sandy Alcantara (645261) 2026 arsenal by game.
-- The 1e-9 nudge keeps exact decimal ties from rounding differently in SQLite and DuckDB.
SELECT
    g.game_date,
    g.game_pk,
    g.home_team,
    g.away_team,
    p.player_name,
    f.pitch_type,
    pt.pitch_name,
    COUNT(*) AS n_pitches,
    ROUND(AVG(f.release_speed) + 1e-9, 4) AS avg_velo_mph,
    ROUND(AVG(f.release_spin_rate) + 1e-9, 4) AS avg_spin_rpm,
    ROUND(AVG(f.pfx_z) * 12.0 + 1e-9, 4) AS avg_ivb_in,
    ROUND(AVG(f.api_break_x_arm) * 12.0 + 1e-9, 4) AS avg_arm_hb_in,
    ROUND(100.0 * SUM(f.is_whiff) / NULLIF(SUM(f.is_swing), 0) + 1e-9, 4) AS whiff_pct,
    ROUND(100.0 * AVG(f.delta_pitcher_run_exp) + 1e-9, 4) AS run_value_per_100
FROM fact_pitches AS f
JOIN dim_games AS g ON g.game_pk = f.game_pk
JOIN dim_players AS p ON p.player_id = f.pitcher_id
JOIN dim_pitch_types AS pt ON pt.pitch_type = f.pitch_type
WHERE f.pitcher_id = 645261
  AND f.game_year = 2026
GROUP BY
    g.game_date, g.game_pk, g.home_team, g.away_team,
    p.player_name, f.pitch_type, pt.pitch_name
ORDER BY g.game_date ASC, g.game_pk ASC, n_pitches DESC, f.pitch_type ASC;
