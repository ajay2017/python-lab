-- C5 cash read (docs/plans/c5-frozen-cash.md Status, owner decision 2 of 2026-12-24). READ-ONLY.
-- Run all four queries in the Supabase SQL editor and paste the results.
--
-- Why this file: the pre-registered read used Railway cron-broker log lines from
-- 12-21 / 12-22 / 12-23, but Railway kept only the 12-23 16:16 run (the older
-- deployments' logs are gone). This replaces it with the same question asked of
-- the end-of-day snapshots. Rule fixed 2026-12-24, BEFORE these rows were seen.
--
-- Question: is the cash figure SnapTrade serves LIVE (it already includes fills
-- made after the holdings refresh stamp) or CACHED (it is the copy as of that stamp)?
--
-- Pre-registered rule:
--   For each account_daily_snapshots row D, its save t = cash_as_of; its stamp S =
--   holdings_refreshed_newest of the broker_connection_status run whose checked_at
--   is within 10 minutes before t (no such run, or a hand-entered cash -> the row
--   doesn't qualify). For consecutive qualifying rows D -> D' (saves t -> t', stamps S -> S'):
--     fill effect: BUY = -shares*price, SELL = +shares*price;
--     live   = sum of fill effects with traded_at in (t, t']  + income + flows in (D, D']
--     cached = sum of fill effects with traded_at in (S, S'] + income + flows in (D, D']
--     tol    = max($25, 2% of the summed |fill effect| over both windows)
--   A pair QUALIFIES only if |live - cached| > 2 * tol.
--   A traded_at with fractional seconds is a LOG time (the fill was at or before it):
--   if moving such a fill before the stamp would change live or cached, compute
--   both ways and the pair counts only when the verdict is the same both ways.
--   Verdict per pair: LIVE if |actual - live| <= tol; CACHED if |actual - cached| <= tol;
--   else no verdict.  (actual = cash(D') - cash(D))
--   Overall: LIVE if >= 2 qualifying pairs read LIVE and none reads CACHED;
--            CACHED if >= 2 read CACHED and none reads LIVE; otherwise AMBIGUOUS.
--   AMBIGUOUS -> treated as CACHED (the tight direction). CACHED -> a planner pass
--   on design point 4 (the frame-ok path takes gap buys off the cash side).
-- Expected qualifying pairs (from the Q0 read, before cash was seen): 12-07 -> 12-08
-- (OKTA buy 14:22 after the 12:03 stamp) and 12-10 -> 12-11 (CRWD / OKTA / SNOW / ANT
-- buys 13:40-15:58 after the 12:02 stamp). Others are checked by the same rule.

-- 1. End-of-day cash, and which save it came from (times in ET).
SELECT snapshot_date,
       cash_balance,
       cash_as_of AT TIME ZONE 'America/New_York' AS cash_as_of_et,
       gross_book,
       leverage
FROM account_daily_snapshots
WHERE snapshot_date BETWEEN DATE '2026-12-01' AND DATE '2026-12-23'
ORDER BY snapshot_date;

-- 2. Fills with prices over the same window (times in ET).
SELECT traded_at AT TIME ZONE 'America/New_York' AS traded_et,
       ticker, action, shares, price,
       round(shares * price, 2) AS amount
FROM trades
WHERE traded_at >= TIMESTAMPTZ '2026-12-01 00:00 America/New_York'
  AND traded_at <  TIMESTAMPTZ '2026-12-24 00:00 America/New_York'
ORDER BY traded_at;

-- 3. Deposits / withdrawals.
SELECT flow_date, flow_type, amount, note
FROM account_flows
WHERE flow_date BETWEEN DATE '2026-12-01' AND DATE '2026-12-23'
ORDER BY flow_date;

-- 4. Dividends, interest and fees.
SELECT event_date, event_type, ticker, amount
FROM snaptrade_income_events
WHERE event_date BETWEEN DATE '2026-12-01' AND DATE '2026-12-23'
ORDER BY event_date;

-- RESULT 2026-12-24 (owner ran all four): LIVE. Qualifying pairs, live / cached / actual:
--   12-04 -> 12-07: -1121.83 (incl. 2 x $0.01 interest) / -1587.96 (-491.98 if the 12-04 log-time fills were before the stamp) / -1121.83  LIVE both ways
--   12-07 -> 12-08: +1068.00 / +438.15 / +1067.98  LIVE
--   12-09 -> 12-10:  -518.40 / -404.00 (+423.60 if TGT filled before 12:02) / -518.39  LIVE both ways
--   12-10 -> 12-11:     0.00 / -114.40 (-942.00 without TGT) / 0.00  LIVE both ways
-- None read CACHED. No account_flows; income = 2 x $0.01 interest on 12-07. The other pairs
-- did not qualify (live = cached, or a log-time fill made them ambiguous) and all matched the fills
-- within $1.02 except 12-22 -> 12-23 (-527.28 vs -507.84, inside the $25 tolerance).
