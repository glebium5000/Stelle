"""Synthetic game events: sessions, level progress and purchases.

Each player gets five sessions of eight events: session_start, three
level_start and level_complete pairs that stop early when a player churns,
a purchase or an ad view, and session_end.
"""

from pathlib import Path

from fixtures._sql import connect, copy_to_parquet

DEFAULT_PLAYERS = 500
EVENTS_PER_PLAYER = 40


def query(players: int, seed: int) -> str:
    s = int(seed)
    return f"""
WITH base AS (
    SELECT
        i,
        i // {EVENTS_PER_PLAYER} + 1 AS player_id,
        (i % {EVENTS_PER_PLAYER}) // 8 AS session_no,
        i % 8 AS step
    FROM range({int(players) * EVENTS_PER_PLAYER}) t(i)
),
players AS (
    SELECT DISTINCT
        player_id,
        hash(player_id, {s}, 1) % 180 AS start_day,
        ['ios', 'android', 'pc'][1 + (hash(player_id, {s}, 2) % 3)::INTEGER] AS platform,
        ['GB', 'DE', 'US', 'BR', 'JP', 'KR'][1 + (hash(player_id, {s}, 3) % 6)::INTEGER]
            AS country,
        hash(player_id, {s}, 4) % 5 AS churn_after
    FROM base
)
SELECT
    b.i + 1 AS event_id,
    b.player_id::INTEGER AS player_id,
    (b.player_id * 10 + b.session_no)::BIGINT AS session_id,
    TIMESTAMP '2026-01-01'
        + to_days(p.start_day::INTEGER + b.session_no * 2)
        + to_minutes((b.step * 3 + hash(b.i, {s}, 5) % 3)::BIGINT) AS ts,
    CASE
        WHEN b.step = 0 THEN 'session_start'
        WHEN b.step = 7 THEN 'session_end'
        WHEN b.step = 6 THEN
            CASE WHEN hash(b.i, {s}, 6) % 10 < 2 THEN 'purchase' ELSE 'ad_view' END
        WHEN b.step % 2 = 1 THEN 'level_start'
        ELSE 'level_complete'
    END AS event_type,
    CASE WHEN b.step BETWEEN 1 AND 5
        THEN (b.session_no * 3 + (b.step + 1) // 2)::INTEGER END AS level,
    CASE WHEN b.step = 6 AND hash(b.i, {s}, 6) % 10 < 2
        THEN [0.99, 4.99, 9.99, 19.99][1 + (hash(b.i, {s}, 7) % 4)::INTEGER]::DECIMAL(8, 2)
    END AS amount,
    p.platform,
    p.country
FROM base b
JOIN players p USING (player_id)
WHERE b.session_no <= p.churn_after
ORDER BY event_id
"""


def generate(out: Path, players: int = DEFAULT_PLAYERS, seed: int = 7) -> Path:
    con = connect()
    try:
        return copy_to_parquet(con, query(players, seed), out)
    finally:
        con.close()
