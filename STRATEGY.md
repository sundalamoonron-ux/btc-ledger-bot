# STRATEGY.md — btc-ledger-bot

## Idea in one line

Only ride a trend that has already proved itself: buy an asset when its
3-hour moving average sits more than 3% above its 24-hour moving average,
sell it all when the fast average falls back below the slow one, and otherwise
sit in BTC. The score is `final BTC × (1 − worst drawdown)`, so the strategy
is built around drawdown control first and upside second.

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
  (3%) and only exits on a confirmed reversal (moving-average cross).

## The decision rule (per asset, independent)

Keep the closes. Let `F` = mean of the last 12 closes (3 hours) and `S` =
mean of the last 96 closes (24 hours), compared in exact integer arithmetic
(`fast_sum * 96` vs `slow_sum * 12` — no floats anywhere).

- **Not holding, and `F > S × 1.03`:** buy **30%** of total holdings.
  The 3% filter is the whole point: in a flat or falling market the fast
  average rarely gets 3% above the slow one, so the bot usually never trades
  and keeps its starting 1 BTC (score exactly 1.0) instead of bleeding fees.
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
| **this bot (MA 12/96, 3%, 30%)** | **1.0161** | **1.0346** | **1.78%** | **3** |

Buy-and-hold scores higher *on this one window* because the whole window was
a strong uptrend — but it is a bet on direction: on the same window mirrored
into a downtrend it scores 0.82. This bot's robustness across scenarios:

| scenario | score | trades |
|---|---|---|
| practice (uptrend) | 1.0161 | 3 |
| mirror (same path, downtrend) | 1.0000 | 0 |
| time-reversed (downtrend) | 1.0000 | 0 |
| synthetic flat random walk | 0.9879 | 2 |
| synthetic downtrend (−0.04%/candle) | 1.0000 | 0 |
| synthetic uptrend (+0.04%/candle) | 1.0292 | 2 |

The choice is deliberate: give up part of the upside in a strong uptrend in
exchange for never riding a downtrend down and never churning in chop. The
final window (11–14 Dec) is unrecorded, so the strategy is picked for its
worst case (~0.99) and its expected value across up/flat/down scenarios, not
for its best case on the practice window.

## Risks and limits

- If the final window trends up from the very first candle, the bot enters
  late (it needs 96 closes before the slow average exists, plus a 3% gap),
  so it captures only part of the move.
- If a trend reverses sharply, the moving-average exit lags: the bot can give
  back part of the gain before the fast average crosses below the slow one.
- The bot holds at most three positions and never shorts; in a long,
  grinding downtrend it simply stays in BTC.
