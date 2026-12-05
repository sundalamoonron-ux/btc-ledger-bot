# STRATEGY.md — btc-ledger-bot

## Idea in one line

Only ride a trend that has already proved itself: buy an asset when its
2-hour moving average sits more than 1.4% above its 12-hour moving average,
sell it all when the fast average falls back below the slow one, and otherwise
sit in BTC. The score is `final BTC × (1 − worst drawdown)`, so the strategy
is built around drawdown control first and upside second — but the 1.4%
filter is deliberately low enough that the bot also trades a steady grind
up, where a 2–3% filter never fires at all (and an entry with no filled
trade can take no prize, however high its score).

## The rules that shape it

- Each line is one 15-minute candle for one asset (ETH, SOL or RAY, quoted in
  BTC). An order decided on a line fills at the open of that asset's *next*
  candle, with a 0.3% fee, and every trade must be 20–100% of total holdings.
- 15-minute candle momentum is a trap here: on the practice window the
  lag-1 autocorrelation of 15-minute returns is about −0.13 (ETH) and −0.16
  (SOL) — up candles tend to be followed by down candles. The kit's momentum
  baseline (buy 20% on an up candle, sell on a down candle) churns 440 trades
  and scores **0.62 BTC** on the practice window. So this bot never trades on
  a single candle.
- Fees and the one-candle fill lag eat small edges. A round trip costs 0.6%
  in fees alone, so the bot only enters when the trend is already large
  (1.4% on a 12-hour average) and only exits on a confirmed reversal
  (moving-average cross).

## The decision rule (per asset, independent)

Keep the closes. Let `F` = mean of the last 8 closes (2 hours) and `S` =
mean of the last 48 closes (12 hours), compared in exact integer arithmetic
through one helper, `ma_diff = fast_sum * 48 − slow_sum * 8` (the sign of
`F − S`, scaled; no floats anywhere).

- **Not holding, and `F > S × 1.014`:** buy **30%** of total holdings.
  The 12-hour slow average (instead of 24 hours) means the bot can trade
  from hour 12 of the 72-hour window instead of hour 24; the 1.4% filter
  (instead of 3%) means it enters the final rally about a day earlier and
  also catches a steady grind, where the old filter never fired.
- **Holding, and `F < S`:** sell **100%** — the whole position, however
  small it has become.
- Otherwise hold. At most one open position per asset, no pyramiding, no
  re-entry until the trend re-confirms after an exit.

## Position sizing and honest accounting

The bot tracks its own account the way the replay does: BTC balance,
positions, latest closes, and pending orders. A buy's spend is
`floor(equity × 30 / 100)` where equity is the BTC balance plus positions at
their latest closes, and a buy is only sent when the spend fits the BTC
balance less the spends of buys still waiting to fill — so the replay never
rejects it for insufficient BTC. A pending order is applied when the asset's
next line arrives (its open is the fill price); if the asset has no candle at
the next step the order was rejected and the state is left unchanged.

30% per asset caps the damage of any single entry: with all three assets
bought, at most 90% of holdings is ever exposed, and a 2% fall in all three
together is only ~1.8% of equity.

## Determinism

Pure integer arithmetic, no randomness, no clock, no network, no dict-order
dependence (assets are handled in the fixed order ETH, SOL, RAY as the lines
arrive). Two runs on the same candles give byte-identical decisions
(verified locally: two subprocess runs over the 864-line practice window
produced identical output).

## Backtests (exact integer replay of the house ledger rules)

Practice window (1–4 Dec 2026, 288 steps, all three assets up 7–10% vs BTC):

| strategy | score | final BTC | worst DD | trades |
|---|---|---|---|---|
| hold (no trade) | 1.0000 | 1.0000 | 0.00% | 0 |
| momentum baseline (kit) | 0.6209 | 0.7880 | 21.20% | 440 |
| buy-and-hold 33% each | 1.0544 | 1.0809 | 2.45% | 3 |
| previous bot (MA 12/96, 3%, 30%) | 1.0161 | 1.0346 | 1.78% | 3 |
| **this bot (MA 8/48, 1.4%, 30%)** | **1.0383** | **1.0571** | **1.78%** | **5** |

Buy-and-hold scores higher *on this one window* because the whole window was
a strong uptrend — but it is a bet on direction: on the same window mirrored
into a downtrend it scores 0.82. This bot's robustness across scenarios
(practice replayed through the exact house rules; mirror = price path
inverted; reversed = time-reversed; flat/choppy/crash/V-shape = synthetic):

| scenario | this bot | previous bot |
|---|---|---|
| practice (uptrend) | 1.0383 (5 trades) | 1.0161 (3) |
| mirror (downtrend) | 0.9907 (2 trades) | 1.0000 (0) |
| time-reversed (downtrend) | 0.9901 (2 trades) | 1.0000 (0) |
| synthetic flat random walk | 1.0000 (0) | 1.0000 (0) |
| synthetic steady grind up (+0.04%/candle) | 1.0557 (3 trades) | 1.0000 (0) |
| synthetic steady grind down | 1.0000 (0) | 1.0000 (0) |
| synthetic choppy (mean-reverting) | 1.0000 (0) | 1.0000 (0) |
| crash (up, then −10% in 5h) | 1.0000 (0) | 1.0000 (0) |
| V-shape (up, −3%, up again) | 1.0000 (0) | 1.0000 (0) |

Worst case across all nine scenarios: **0.9901** — the bot never loses more
than ~1% in any tested regime, while capturing most of an uptrend (1.0383
practice, 1.0557 grind-up). Note the trade-off that was deliberately
accepted: on a pure downtrend this bot makes 2 small losing trades
(0.99) instead of sitting out at 1.00 — because an entry with no filled
trade ranks below every entry that traded and can take no prize, so a
~1% cost buys prize eligibility in regimes where the field mostly loses
far more (buy-and-hold ≈ 0.82 mirrored; momentum ≈ 0.62 on practice).

## Variants tried and rejected (same backtests)

- **Momentum entry** (buy when close beats the close 12–48 steps ago):
  practice up to 1.045, but 0.86–0.95 on downtrends — the entry fires on
  local bounces inside a downtrend. Rejected.
- **Pyramiding** (20% on cross, +20% at 1.5% gap, +20% at 3% gap):
  27–33 trades on practice, score 1.01, worst 0.93 — the gap>0 first
  leg fires constantly in chop. Rejected.
- **Trailing stops** (exit 2–5% below the position's peak): practice
  1.01 with 15 trades (the exit fires, the MA condition is still true,
  the bot re-buys at once — churn). Rejected.
- **Equity stop** (sell all if equity falls 1.5–2% below its peak):
  practice as low as 0.89 — it fires on intraday noise and locks in
  losses, then re-buys. Rejected.
- **Exit hysteresis** (wait until fast is 25–100bp below slow before
  selling): practice 1.030–1.033, worst down to 0.974 — waiting gives
  back more gains. Rejected.
- **Lower entry thresholds** (100bp): practice 1.032 but 0.94 on choppy
  and 0.94 on downtrends — too trigger-happy. **Higher thresholds**
  (200bp): practice 1.032 but 0 trades on a steady grind-up — the
  eligibility hole this rewrite fixes. Both rejected.
- **Confirmation filters** (fast MA must be rising; close must be above
  the slow MA) and **post-exit cooldowns**: no change on any scenario —
  the MA condition already implies them. Not needed.

## Verification (after the rewrite)

- Exact-integer replay of the house rules over the practice window,
  run as a real subprocess (`python3 -P -s main.py`, 864 lines in,
  864 decisions out): score **1.0383**, final BTC **1.0571**, worst
  drawdown **1.78%**, **5 trades**, 0 rejected orders, 0 bytes on stderr.
- Two subprocess runs on the same feed produce byte-identical output.
- After the `ma_diff` refactor (entry/exit through one helper), the
  replay was re-run: identical decisions, identical score.
- The numbers in the tables above come from the same replay code, run
  over the practice window and the eight stress scenarios listed.

## Risks and limits

- If the final window trends up from the very first candle, the bot enters
  late (it needs 48 closes before the slow average exists, plus a 1.4%
  gap), so it captures only part of the move.
- If a trend reverses sharply, the moving-average exit lags: the bot can give
  back part of the gain before the fast average crosses below the slow one.
- The bot holds at most three positions and never shorts; in a long,
  grinding downtrend it makes at most a couple of small losing trades and
  otherwise stays in BTC.
