# STRATEGY.md — btc-ledger-bot v2

## Idea in one line

Only ride a trend the whole market agrees on: buy an asset when its 2-hour
moving average sits more than 1.4% above its 12-hour moving average **and**
at least one other asset's average shows the same kind of gap (above 1.0%),
sell it all when its fast average falls back below its slow one, and
otherwise sit in BTC. The score is `final BTC × (1 − worst drawdown)`, so
the strategy is built around drawdown control first and upside second.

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
- The practice window's shape (see below) is 60 hours of chop and then a
  15-hour vertical rally. The rally is market-wide — all three assets rise
  together — while the chop is asset-specific noise. That asymmetry is what
  the confirmation rule exploits.

## The decision rule (per asset, independent except for confirmation)

Keep the closes. Let `F` = mean of the last 8 closes (2 hours) and `S` =
mean of the last 48 closes (12 hours), compared in exact integer arithmetic
through one helper, `gap_bp = (F − S) / S × 10000` (no floats anywhere).

- **Not holding, and the gap is more than 140bp, and at least TWO assets
  (this one included) currently have a gap above 100bp:** buy **33%** of
  total holdings. The other assets' gaps are as of their most recent lines
  (at most one step stale, in the fixed ETH, SOL, RAY line order).
  The 12-hour slow average (instead of 24 hours) means the bot can trade
  from hour 12 of the 72-hour window instead of hour 24; the 1.4% filter
  means it enters a rally about a day earlier than a 3% filter and also
  catches a steady grind, where the old filter never fired.
  33% is the largest flat size that still lets all three assets be bought:
  three 33% buys just fit in 1 BTC. At 40–50% the third asset's buy no
  longer fits the remaining balance, so only two assets get bought.
  If the full 33% does not fit the remaining balance (the first two assets
  rallied hard before this one confirms), the bot falls back to the 20%
  minimum rather than missing the asset entirely.
- **Holding, and the gap falls below 0:** sell **100%** — the whole
  position, however small it has become. The exit needs no confirmation:
  exits cut losses, so they stay fast.
- Otherwise hold. At most one open position per asset, no pyramiding, no
  re-entry until the trend re-confirms after an exit.

## Position sizing and honest accounting

The bot tracks its own account the way the replay does: BTC balance,
positions, latest closes, and pending orders. A buy's spend is
`floor(equity × 33 / 100)` where equity is the BTC balance plus positions at
their latest closes, and a buy is only sent when the spend fits the BTC
balance less the spends of buys still waiting to fill — so the replay never
rejects it for insufficient BTC. A pending order is applied when the asset's
next line arrives (its open is the fill price); if the asset has no candle at
the next step the order was rejected and the state is left unchanged.

33% per asset caps the damage of any single entry: with all three assets
bought, 99% of holdings is exposed at most, and a 2% fall in all three
together is only ~2% of equity.

## Determinism

Pure integer arithmetic, no randomness, no clock, no network, no dict-order
dependence (assets are handled in the fixed order ETH, SOL, RAY as the lines
arrive; the confirmation count reads each asset's latest gap, which is a
function of the lines alone). Two runs on the same candles give
byte-identical decisions (verified locally: two subprocess runs over the
864-line practice window produced identical output).

## Backtests (exact integer replay of the house ledger rules)

Practice window (1–4 Dec 2026, 288 steps): the first 60 hours are chop
(all three assets between 97 and 101 indexed), the last ~15 hours are a
vertical rally (ETH +9.5%, SOL +7.1%, RAY +9.9% vs BTC over the window).

| strategy | score | final BTC | worst DD | trades |
|---|---|---|---|---|
| hold (no trade) | 1.0000 | 1.0000 | 0.00% | 0 |
| momentum baseline (kit) | 0.6209 | 0.7880 | 21.20% | 440 |
| buy-and-hold 33% each | 1.0544 | 1.0809 | 2.45% | 3 |
| v1 (MA 8/48, 1.4%, 30%, no confirmation) | 1.0383 | 1.0571 | 1.78% | 5 |
| **v2 (this bot: + cross-confirmation, 33%)** | **1.0425** | **1.0632** | **1.95%** | **3** |

v2's three trades are exactly the rally buys (RAY step 233, ETH 235, SOL 236
— the same steps v1 entered). The two trades v2 removes are v1's chop
buy/sell in RAY (steps 124/163), which lost money; the confirmation rule
blocks them because no other asset's gap cleared 1.0% at the time. The
slightly higher drawdown (1.95% vs 1.78%) is the price of the larger size
during the rally's mid-rally pullback — the final BTC gain outweighs it.

Buy-and-hold scores higher *on this one window* because the whole window was
a strong uptrend — but it is a bet on direction: on the same window mirrored
into a downtrend it scores 0.82. This bot's robustness across scenarios
(practice replayed through the exact house rules; mirror = price path
inverted; reversed = time-reversed; flat/choppy/crash/V-shape = synthetic):

| scenario | v2 | v1 |
|---|---|---|
| practice (uptrend) | 1.0425 (3 trades) | 1.0383 (5) |
| mirror (downtrend) | 1.0000 (0) | 0.9907 (2) |
| time-reversed (downtrend) | 1.0000 (0) | 0.9901 (2) |
| synthetic flat random walk | 1.0000 (0) | 1.0000 (0) |
| synthetic steady grind up (+0.04%/candle) | 1.0495 (3) | 1.0557 (3) |
| synthetic steady grind down | 1.0000 (0) | 1.0000 (0) |
| synthetic choppy (mean-reverting) | 1.0000 (0) | 1.0000 (0) |
| crash (up, then −10% in 5h) | 1.0000 (0) | 1.0000 (0) |
| V-shape (up, −3%, up again) | 1.0000 (0) | 1.0000 (0) |

Worst case across all nine scenarios: **1.0000** — v2 never loses anything
in any tested regime (v1's worst was 0.9901). The confirmation bar is what
does it: in every non-rally regime, two assets never clear 1.0% at once, so
the bot simply sits in BTC. The one regime where v2 trails v1 is the pure
steady grind (1.0495 vs 1.0557) — the grind's MA gaps build more slowly, so
entries fire a little later.

## Variants tried and rejected (same backtests)

- **Donchian breakout entry** (buy on a close above the N-close high):
  practice 0.98–1.03, worst 0.84–0.95 — the chop whipsaws it into 14–70
  trades. The 15-minute negative autocorrelation punishes every breakout.
  Rejected.
- **Momentum / hybrid entry** (MA gap + 6/12/24-close momentum leg):
  practice up to 1.041, but worst 0.92–0.98 — the momentum leg fires on
  local bounces inside downtrends. Rejected.
- **Pyramiding** (20% on cross, +20% at 1.5% gap, +20% at 3% gap):
  27–33 trades on practice, score 1.01, worst 0.93. Rejected.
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
  (200bp): practice 1.032 but 0 trades on a steady grind-up. Both rejected.
- **40–50% buys**: only two assets fit in 1 BTC, so the third asset is
  missed; practice 1.028–1.032. Rejected.
- **Staged sizing** (50% first asset, 30% second, 20% third): practice
  1.0408 but worst 0.9835 — the concentrated first leg hurts in
  downtrends. Rejected.
- **Persist filters** (gap must hold 2–3 closes): practice 1.033–1.035,
  no gain over v1. Rejected.
- **Confirmation filters** (fast MA must be rising; close must be above
  the slow MA) and **post-exit cooldowns**: no change on any scenario —
  the MA condition already implies them. Not needed.

## Verification (after the rewrite)

- Exact-integer replay of the house rules over the practice window,
  run as a real subprocess (`python3 -P -s main.py`, 864 lines in,
  864 decisions out): score **1.0425**, final BTC **1.0632**, worst
  drawdown **1.95%**, **3 trades**, 0 rejected orders, 0 bytes on stderr.
- Two subprocess runs on the same feed produce byte-identical output.
- After the 20% fallback edit (a buy that does not fit at 33% falls back
  to 20% instead of holding), the replay was re-run: identical decisions,
  identical score — the fallback never fires on the tested regimes.
- The numbers in the tables above come from the same replay code, run
  over the practice window and the eight stress scenarios listed.

## Risks and limits

- If the final window trends up from the very first candle, the bot enters
  late (it needs 48 closes before the slow average exists, plus a 1.4%
  gap), so it captures only part of the move.
- If a trend reverses sharply, the moving-average exit lags: the bot can give
  back part of the gain before the fast average crosses below the slow one.
- If the final window's rally is in a single asset while the other two stay
  flat, the confirmation rule blocks the entry entirely and the bot scores
  1.0000 with no filled trade. Rallies in this market have historically
  been market-wide (all three assets share the BTC leg), which is the bet
  this rule makes — and in the practice window it is exactly what happened.
- The bot holds at most three positions and never shorts; in a long,
  grinding downtrend it makes no losing trades at all and stays in BTC.
