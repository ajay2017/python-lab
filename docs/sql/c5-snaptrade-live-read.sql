-- C5-0 (docs/plans/c5-frozen-cash.md, Q0): does SnapTrade serve live holdings
-- even when its refresh stamp is old? READ-ONLY. Run both queries in the
-- Supabase SQL editor and paste or screenshot the results.
--
-- Pre-registered rule (fixed 2026-12-23, before any data is seen):
--   LIVE   if, between two same-day runs with positions_read_ok true on both,
--          positions_sig changed while BOTH holdings_refreshed_oldest and
--          holdings_refreshed_newest are unchanged, AND a fill was logged
--          between the two runs' checked_at (a sig change with no logged fill
--          is ignored: the Managed account or a dividend reinvest).
--   CACHED if positions_sig changes only when a refresh stamp changes, across
--          at least 3 trading days with a logged fill between the 11:15 and
--          16:15 ET runs.
--   Otherwise AMBIGUOUS -> treated as CACHED (floor at the stamp).

-- 1. The last 40 broker runs (times in ET).
SELECT checked_at                AT TIME ZONE 'America/New_York' AS checked_et,
       holdings_refreshed_oldest AT TIME ZONE 'America/New_York' AS oldest_et,
       holdings_refreshed_newest AT TIME ZONE 'America/New_York' AS newest_et,
       holdings_stamp_missing,
       positions_read_ok,
       snapshot_saved,
       any_linked_disabled,
       positions_sig
FROM broker_connection_status
ORDER BY checked_at DESC
LIMIT 40;

-- 2. Fills logged over the same window (times in ET).
SELECT traded_at AT TIME ZONE 'America/New_York' AS traded_et,
       ticker, action, shares
FROM trades
WHERE traded_at >= NOW() - INTERVAL '21 days'
ORDER BY traded_at DESC;

-- RESULT 2026-12-24 (owner ran both): AMBIGUOUS under the rule above, treated as CACHED.
-- Rule defect, recorded after the fact and NOT used to re-read the result: the broker stamp
-- refreshes between the 11:15 and 16:15 ET runs every day, so the same-day LIVE clause could
-- never fire. Positions read fresher than the stamp on every overnight pair with a fill (11/11).
-- The cash figure is settled separately (docs/plans/c5-frozen-cash.md Status, pre-registered cash read).
