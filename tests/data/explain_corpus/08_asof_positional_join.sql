SELECT t.txn_id, r.rate, g.event_type
FROM transactions t
ASOF JOIN fx_rates r ON t.currency = r.currency AND t.ts >= r.valid_from
POSITIONAL JOIN game_events g
