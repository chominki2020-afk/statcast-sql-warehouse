-- Q1: key order matches LAG's PARTITION BY / ORDER BY, so the window needs no sort.
CREATE INDEX idx_fact_year_seq ON fact_pitches (
    game_year, game_pk, at_bat_number, pitch_number,
    pitcher_id, pitch_type, release_speed, release_pos_x, release_pos_z,
    is_swing, is_whiff, delta_pitcher_run_exp
);

-- Q2: key order matches the pitcher-game ROW_NUMBER window.
CREATE INDEX idx_fact_year_fatigue ON fact_pitches (
    game_year, game_pk, pitcher_id, at_bat_number, pitch_number,
    pitch_type, release_speed, pfx_z, arm_angle, n_thruorder_pitcher,
    delta_pitcher_run_exp
);

-- Q3: balls is required for the Hitter-Ahead bucket; without it the index does not cover.
CREATE INDEX idx_fact_year_leverage ON fact_pitches (
    game_year, strikes, balls, on_2b, on_3b, pitch_type,
    is_swing, is_whiff, delta_pitcher_run_exp
);

-- Q4: partial; a query must repeat this exact description predicate to use it.
CREATE INDEX idx_fact_framing_taken ON fact_pitches (
    game_year, catcher_id, plate_x, plate_z, sz_top, sz_bot, description
) WHERE description IN ('called_strike', 'ball');

-- Q5: partial; only tracked swings carry bat_speed (description needed to restrict Hard-Hit% to balls in play).
CREATE INDEX idx_fact_batspeed ON fact_pitches (
    game_year, batter_id, description, bat_speed, swing_length, launch_speed, estimated_woba
) WHERE bat_speed IS NOT NULL;

-- Q6, AP1 and AP2: selective single-pitcher seek.
CREATE INDEX idx_fact_pitcher_lookup ON fact_pitches (
    pitcher_id, game_year, game_date, game_pk, pitch_type,
    release_speed, release_spin_rate, pfx_z, api_break_x_arm,
    is_swing, is_whiff, delta_pitcher_run_exp
);

CREATE INDEX idx_games_year_date ON dim_games (game_year, game_date, game_pk);

ANALYZE;
