-- Statcast star schema (SQLite 3.42). Grain of fact_pitches: one row per pitch.

CREATE TABLE dim_games (
    game_pk    INTEGER PRIMARY KEY,
    game_date  TEXT    NOT NULL,
    game_year  INTEGER NOT NULL,
    game_type  TEXT    NOT NULL,
    home_team  TEXT    NOT NULL,
    away_team  TEXT    NOT NULL
);

CREATE TABLE dim_players (
    player_id    INTEGER PRIMARY KEY,
    player_name  TEXT,
    throws       TEXT,
    height_in    REAL,
    weight_lb    REAL,
    birth_date   TEXT,
    is_pitcher   INTEGER NOT NULL DEFAULT 0,
    is_batter    INTEGER NOT NULL DEFAULT 0,
    is_catcher   INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE dim_pitch_types (
    pitch_type   TEXT PRIMARY KEY,
    pitch_name   TEXT NOT NULL,
    pitch_group  TEXT NOT NULL
);

CREATE TABLE fact_pitches (
    game_pk                       INTEGER NOT NULL,
    at_bat_number                 INTEGER NOT NULL,
    pitch_number                  INTEGER NOT NULL,
    game_date                     TEXT    NOT NULL,
    game_year                     INTEGER NOT NULL,
    pitcher_id                    INTEGER NOT NULL,
    batter_id                     INTEGER NOT NULL,
    catcher_id                    INTEGER,
    inning                        INTEGER NOT NULL,
    inning_topbot                 TEXT    NOT NULL,
    outs_when_up                  INTEGER NOT NULL,
    balls                         INTEGER NOT NULL,
    strikes                       INTEGER NOT NULL,
    on_1b                         INTEGER NOT NULL,
    on_2b                         INTEGER NOT NULL,
    on_3b                         INTEGER NOT NULL,
    stand                         TEXT,
    p_throws                      TEXT,
    pitch_type                    TEXT,
    release_speed                 REAL,
    release_spin_rate             REAL,
    release_extension             REAL,
    release_pos_x                 REAL,
    release_pos_z                 REAL,
    pfx_x                         REAL,
    pfx_z                         REAL,
    api_break_x_arm               REAL,
    plate_x                       REAL,
    plate_z                       REAL,
    sz_top                        REAL,
    sz_bot                        REAL,
    zone                          INTEGER,
    arm_angle                     REAL,
    description                   TEXT,
    events                        TEXT,
    pitch_result_type             TEXT,
    bb_type                       TEXT,
    launch_speed                  REAL,
    launch_angle                  REAL,
    estimated_woba                REAL,
    woba_value                    REAL,
    woba_denom                    INTEGER,
    delta_run_exp                 REAL,
    delta_pitcher_run_exp         REAL,
    delta_home_win_exp            REAL,
    bat_speed                     REAL,
    swing_length                  REAL,
    n_thruorder_pitcher           INTEGER,
    pitcher_days_since_prev_game  INTEGER,
    bat_score_diff                INTEGER,
    is_swing                      INTEGER NOT NULL,
    is_whiff                      INTEGER NOT NULL,
    PRIMARY KEY (game_pk, at_bat_number, pitch_number)
);
