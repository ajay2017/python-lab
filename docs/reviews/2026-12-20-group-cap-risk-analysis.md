# Correlated-group cap: risk analysis and options (owner decision aid)

**Status:** 2026-12-20, lead (claude-opus-5-5). **Owner answered: §4's recommended set, Q2 = 35%.**, for the owner's answers to `docs/plans/cluster-weight-b-c.md` Q1–Q16. Read-only. The figures marked *assumption* are estimates, not measurements from this account.

## 1. The risk in one line

A bad week for one group costs your equity roughly **group weight × leverage × the group's fall**. The group cap sets the first factor and LeverageLimits B sets the second, so the two values work as a pair, not as separate settings.

Equity loss from a −20% fall in one group (arithmetic):

| Leverage \ group cap | 35% | 40% | 45% | 50% |
|---|---|---|---|---|
| 2.0× | −14% | −16% | −18% | −20% |
| 2.25× | −15.8% | −18% | −20.3% | −22.5% |
| 2.5× | −17.5% | −20% | −22.5% | −25% |
| 3.0× (today's stopgap) | −21% | −24% | −27% | −30% |

For reference: today's group (42.4%) at 2.02× is **−17.1%**. The 10-12 to 10-19 episode cost **−22% of equity**, from one high-beta AI pocket at about 3× (memory `loss_attribution_2026_10_19`).

**How often does a group fall 20%?** *Assumption:* high-beta names like these run at about 50% annual volatility. Four names with an average correlation of 0.54 move together at about 40% a year, which is about 11.5% a month. A −20% month is then roughly a 1-in-20 month on a normal curve, and more often in practice, because sell-offs are fatter-tailed than that. Over a quarter, a −20% move is about a 1-in-6 event. Your book has already had two −15% to −22% equity drops in 2026 (09-23 to 09-30, and 10-09 to 10-16).

**The blind spot no value fixes.** Correlations rise in a sell-off. On 10-19 *every* loser was AI or high-beta, including names that might not have linked at 0.65 in calm weeks. So a group measured on calm-week correlation understates the cluster you actually hold in a crash. The group cap is a partial defense. Leverage is the main one, and your held stops and the risk-off trim are the sell-side backstops.

## 2. What the cap can and cannot cost you

- **It never sells.** A wrong value can't force a loss. The worst a too-tight cap does is skip adds or new buys into the group.
- **Today it costs nothing.** The S&P 500 trend hold already holds every app buy, and the cap runs after that hold. Until the hold lifts, the cap's only visible effects are the Home line, an "Also held when the trend lifts: …" line on the greyed cards you override from, and the Trade Journal preview. Your overrides are never blocked.
- **After the lift, the cost is upside in the hottest pocket.** The AI / high-beta pocket made about $2,100 of the +$3,861 from 08-01 to 10-19 before giving back about $960 in one week. A cap steers new money away from it while it is above the cap. Under your 12-20 rule (a right buy = right name + right call + **right size**), a buy that pushes an over-cap group further over is a wrong size, so this is not a lost opportunity under that rule.
- **The group shrinks by dilution, not only by selling.** At 42.4%, getting under 35% without selling needs the rest of the book to grow by about 21% (non-group buys, or the group falling relative to the rest).

**So:** before the hold lifts, a wrong value costs almost nothing and can be corrected. After the lift, too tight costs upside in one pocket, and too loose leaves the 10-19 pattern open. The safe sequence is to pick now and re-check with real data at the lift (§4).

## 3. Each question: options, risk each way, recommendation

**Q1 Shape: what the cap does.**
- *Hold only:* simplest. Risk: overshoot. A group at 34% can take one 10–15% buy and land at 45–49%, and two same-day buys compound that. The sector cap has the same gap today (Q11).
- *Hold + room (sized so the group stays at or under the cap after the buy):* no overshoot. Cost: it waits for LeverageLimits B's room framework, so it ships later.
- *Hold + room + trim:* would actually shrink today's 42.4%. Risk: selling on membership that rests on ANT's ~21 days of data (a link can flip day to day, §Q4), plus taxes and churn. It also collides with leverage sell leg C, and two separate sell sizers can double-sell.
- **Recommend hold + room, staged:** hold first (C1–C4), room when B-core ships (C5), no trim now.

**Q2 Cap value.** Options from §1's table:
- **35%:** same number as your own override rule and the sector cap (one number on screen). Today's group is over it, so no adds to ANT / CRWD / OKTA / SNDK and no correlated new buys after the lift, until dilution brings it under. At 2.0× it limits the bad-month hit to −14%; at 2.5×, −17.5%.
- **40%:** a new number. Still over today. −16% at 2.0×, −20% at 2.5×.
- **45% / 50%:** room for more buys today. 50% equals tripwire (iv), so the cap would only start at the line where you already said "act now". −18% to −25%.
- Risk of too tight: post-lift upside in the AI pocket. Risk of too loose: a repeat of 10-19 at whatever leverage limit you pick.
- **Recommend 35%,** paired with your LeverageLimits B Q1 value so that cap × leverage × 20% stays at or under the equity drop you accept. For example, 35% at 2.0–2.25× ≈ −14% to −16%, under the −17% you carry today. **Re-check it at the lift** using the "Also held when the trend lifts" lines: if they show the cap holding most good picks, loosen it with that evidence.

**Q3 Which pairs count as linked.**
- *0.65 (recommended):* the same definition Home and the 🕸 tab already use, so one group everywhere.
- *0.80:* only CRWD–OKTA qualifies today, so the group is 2 names and the cap almost never binds. Too loose, given the crash blind spot in §1.
- *0.50:* closer to how names behave in a sell-off, but it likely pulls in most of the AI theme and holds much more. Too tight to start with, and it would be a second group definition beside Home's.
- **Recommend 0.65.**

**Q4 Look-back K (how long a broken link still counts).** New links count immediately whatever K is. K only sets how slowly a name leaves the group.
- *K = 1:* the group can flip daily on ANT's noisy links (±0.12 at 21 days of data), so the app could say "held" Monday and "buy" Tuesday, and you could act on a flip day.
- *K = 5 (one week):* absorbs day-to-day noise.
- *K = 10:* steadier, but holds buys for two weeks after a real break.
- **Recommend K = 5.**

**Q5 A name too young to measure (for example an IPO).**
- *Fail closed only when the worst case would breach the cap (recommended):* a young listing is held only when, if it did link, the group would end up over the cap. Today (42.4%, over the cap) that holds any young name that could link, for about its first month (20 trading days).
- *Treat as unlinked:* never holds. Risk: this is exactly how ANT, a young high-beta AI name, joined the group unmeasured. An expected 2027 AI IPO would repeat it.
- **Recommend fail closed (worst case).** The IPO question as a whole sits with YoungListingPolicy, which still waits for its planner.

**Q6 Room sizing.** Same as Q1. **Recommend yes, after B-core.**

**Q7 A group trim (sell leg).**
- *None now (recommended):* today's 42.4% stays until dilution or a fall. Sell-side protection that already exists: each name's held stop, the sector and single-name caps, Sell calls, and the risk-off trim, which on a risk-off day on a fragile book trims the top beta names (these are them).
- *A trim now:* reduces the −17% exposure directly. Risk: selling on noisy membership, taxes and churn, and double-selling beside leverage sell leg C.
- **Recommend none now; design it together with leverage sell leg C.** If you want exposure down sooner, the lever with no code is your own override rule (no buys into the group above 35%), plus letting new buys go elsewhere.

**Q8 📡 Signals pair card.** It says "Consider trimming", which the golden rule doesn't allow. **Recommend option A**, a decision line: "No trim on this pair: …". A sized pair trim is a new sell rule and belongs with Q7.

**Q9 Your own overrides.** **Recommend:** the Trade Journal preview states the app's call and never blocks, because the journal records trades you have already made and blocking would corrupt that record. Count these holds as held calls, so 🎯 My Edge "Bought while held" measures override results honestly.

**Q10 Same-day swap.** **Recommend no special rule.** Weight is live after logged trades, so log the sale first and the buy's preview sees the room. If you log the buy first, the preview reads "would not buy" until the sale is logged. That is a sequence quirk, not a block.

**Q11 Sector cap gap (35% is checked only before a trade).** The sector cap has the same overshoot as Q1's hold-only: a sector at 34% can take one buy that lands it near 45%. **Recommend logging it and folding a per-sector room into C5,** one mechanism for both. Cost: smaller or fewer buys in a sector near 35%. This is a sector-policy change you are approving.

**Q12** Logging only (the row for Q11). **Recommend yes.**

**Q13 Weight basis.** **Recommend pre-trade gross (holdings value), not net capital.** You reversed a net-capital basis on 2026-07-09 because a temporary margin balance made a sector read 166.9% and demanded an ~85% sell-down. Leverage is handled by LeverageLimits B, and gross keeps the two dimensions separate.

**Q14 Gate ids G-39 / G-39g.** **Recommend yes** (bookkeeping).

**Q15 Timing.** **Recommend as planned:** hold and Home line (C1–C4) after Option B, room (C5) after B-core, all before the lift. If tripwire (iv) fires first, C1–C4 move to the front.

**Q16 If the group check can't run at all.** I said earlier I leaned towards holding only the group. **I now recommend the planner's (A), hold every buy.** A missing or young holding doesn't stop the check: it widens the range, which holds only groups that could breach (§3 of the plan). The whole check fails only when the held-price data or the matrix fails outright. That usually comes with a price-data outage that already holds every buy through G-34 (market move unreadable), so (A) should cost few extra buys. *Assumption:* the held-price history and the S&P 500 read share a source. A day where only the held prices fail would hold buys that G-34 doesn't; if that is ever seen, B can be revisited. (B) would need stored state that the plan rejected.

## 4. Recommended answer set

Q1 hold + room, staged · **Q2 35%, set together with LeverageLimits B Q1, re-checked at the lift** · Q3 0.65 · **Q4 K = 5** · Q5 fail closed on worst case · Q6 yes · Q7 no trim now · Q8 A · Q9 preview never blocks, counts as held · Q10 no rule · Q11 log + fold into C5 · Q12 yes · Q13 gross · Q14 yes · Q15 as planned · **Q16 A**.

**The one real trade-off for you:** Q2 together with the leverage limit, i.e. how big a one-group bad month you accept. The table in §1 is the menu. The cap protects only up to the point where a sell-off turns the whole high-beta book into one group; past that, leverage decides the damage.
