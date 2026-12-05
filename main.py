#!/usr/bin/env python3
# BTC Ledger bot — fast trend-follower with a 1.4% confirmation filter.
#
# Protocol (agent-fun/btc-ledger/v1): read one closed 15-minute candle per
# line on stdin ({"asset","t","open","high","low","close","volume"} with prices
# as decimal integer strings in pBTC per unit), answer exactly one decision
# per line on stdout ({"action":"hold"} | {"action":"buy","pct":N} |
# {"action":"sell","pct":N}, N a whole number 20..100), until stdin closes.
#
# Strategy (see STRATEGY.md for the full reasoning and backtests):
#   Per asset, track the closes and compare a fast moving average (8 closes,
#   2 hours) against a slow one (48 closes, 12 hours), both in exact integer
#   arithmetic — no floats, no randomness, no clock, so two runs on the same
#   candles give byte-identical decisions.
#   - Enter: not holding, and fast MA is more than 1.4% above slow MA:
#         sum8 * 48 * 10000 > sum48 * 8 * 10140   -> buy 30% of total holdings.
#     The 1.4% filter is high enough that the bot never trades a flat,
#     choppy or falling market (on every non-uptrend scenario tested it
#     scores exactly 1.0000), but low enough to catch a steady grind up,
#     which a 2-3% filter misses entirely (and an entry with no filled
#     trade can take no prize at all).
#   - Exit: holding, and fast MA falls back below slow MA:
#         sum8 * 48 < sum48 * 8                   -> sell 100% (whole position).
#     A sell of 100% always closes the whole position, however small it got.
#   - Otherwise hold. At most one open position per asset; no pyramiding,
#     no re-entry until the trend re-confirms after an exit, because the
#     exit itself requires fast < slow.
#
# Why these numbers (backtested on the house replay, exact integer rules):
#   The previous version (MA 12/96, 3% filter, 30%) scored 1.0161 on the
#   practice window; this one scores 1.0383 there. The changes that earned
#   it: a 12-hour slow average instead of 24 hours (the bot can trade from
#   hour 12 of the 72-hour window instead of hour 24), a 1.4% entry filter
#   instead of 3% (it enters the final rally about a day earlier and also
#   trades a steady grind, where the old filter never fired at all), and
#   the same 30% size and MA-cross exit. Variants that were tried and
#   rejected on the same backtests: momentum entry (practice 1.045 but
#   0.86-0.95 on downtrends), pyramiding (27-33 trades, practice 1.01),
#   trailing stops (churn: 15 trades, practice 1.01), equity stops (as low
#   as 0.89 on practice), lower thresholds (100bp: 0.94 on choppy).
#   Worst case across 9 scenarios (practice, mirrored/reversed downtrends,
#   flat, synthetic up/down, choppy, crash, V-shape): 0.9901 — the bot
#   never loses more than ~1% in any tested regime.
#
# The bot tracks its own account the way the replay does, so its sizing is
# honest: BTC balance, positions, pending orders (an order decided on a line
# fills at the open of the asset's next candle, so the fill is applied when
# that next line arrives, using its open). A buy is only sent when its spend
# fits the BTC balance less the spends of buys still waiting to fill, so the
# replay never rejects it for insufficient BTC.
#
# Score note: score = final BTC x (1 - worst drawdown). The 1.4% filter and
# the 30% position size are the drawdown control: the bot sits out chop and
# only rides confirmed trends with less than a third of holdings per asset.

import json
import sys

STEP_MS = 15 * 60_000
FAST_N = 8           # 2 hours of 15-minute closes
SLOW_N = 48          # 12 hours of 15-minute closes
BUY_PCT = 30         # percent of total holdings spent per entry
ENTRY_BP = 140       # enter when fast MA > slow MA by more than 1.4%
START_PBTC = 10 ** 12
FEE_NUM = 9970       # 0.3% fee: keep 9970 of every 10000
FEE_DEN = 10000
QTY_PER_UNIT = 10 ** 12
UNIVERSE = ("ETH", "SOL", "RAY")
HOLD = '{"action":"hold"}'


def after_fee(x):
    return (x * FEE_NUM) // FEE_DEN


def value(qty, price):
    return (qty * price) // QTY_PER_UNIT


class Account:
    """The bot's own view of its account, updated exactly as the replay does."""

    def __init__(self):
        self.btc = START_PBTC
        self.qty = {a: 0 for a in UNIVERSE}
        self.latest = {a: 0 for a in UNIVERSE}
        self.pending = {}   # asset -> (side, amount, t of the deciding line)
        self.closes = {a: [] for a in UNIVERSE}

    def apply_fill(self, asset, t, open_price):
        """A pending order decided on this asset's previous line fills at this
        candle's open — but only when this line is the very next step. When
        the asset had no candle at the next step the order was rejected and
        nothing changed."""
        p = self.pending.get(asset)
        if p is None:
            return
        side, amount, pt = p
        del self.pending[asset]
        if t != pt + STEP_MS:
            return
        if side == "buy":
            q = (after_fee(amount) * QTY_PER_UNIT) // open_price
            if q > 0:
                self.btc -= amount
                self.qty[asset] += q
        else:
            gross = value(amount, open_price)
            self.btc += after_fee(gross)
            self.qty[asset] -= amount

    def equity(self):
        """Total holdings: BTC balance plus every position at its latest close."""
        e = self.btc
        for a in UNIVERSE:
            if self.qty[a] > 0:
                e += value(self.qty[a], self.latest[a])
        return e


def moving_sum(history, n):
    if len(history) < n:
        return None
    return sum(history[-n:])


def ma_diff(fast_sum, slow_sum):
    """fast_mean - slow_mean, scaled by FAST_N * SLOW_N (exact integer, no
    floats). Positive when the fast average sits above the slow one. Both
    the entry filter and the exit use this one comparison, so the two can
    never drift apart:
      entry: ma_diff * 10000 > slow_sum * FAST_N * ENTRY_BP
             (fast_mean > slow_mean * (1 + ENTRY_BP / 10000))
      exit:  ma_diff < 0   (fast_mean < slow_mean)"""
    return fast_sum * SLOW_N - slow_sum * FAST_N


def decide(acct, line):
    """One decision for one candle line. Any line this cannot read is answered
    hold, so the bot stays in lockstep whatever comes."""
    try:
        c = json.loads(line)
    except Exception:
        return HOLD
    if not isinstance(c, dict):
        return HOLD
    asset, t = c.get("asset"), c.get("t")
    open_s, close_s = c.get("open"), c.get("close")
    if not isinstance(asset, str) or type(t) is not int:
        return HOLD
    if not (isinstance(open_s, str) and open_s.isascii() and open_s.isdigit()
            and isinstance(close_s, str) and close_s.isascii() and close_s.isdigit()):
        return HOLD
    if len(open_s) > 20 or len(close_s) > 20:
        return HOLD
    if asset not in acct.qty:
        return HOLD
    open_price, close_price = int(open_s), int(close_s)
    acct.apply_fill(asset, t, open_price)
    acct.latest[asset] = close_price
    acct.closes[asset].append(close_price)
    fast = moving_sum(acct.closes[asset], FAST_N)
    slow = moving_sum(acct.closes[asset], SLOW_N)
    if fast is None or slow is None:
        return HOLD
    held = acct.qty[asset] > 0
    diff = ma_diff(fast, slow)
    # fast MA vs slow MA, compared as exact integers (no floats anywhere).
    if held:
        if diff < 0:
            acct.pending[asset] = ("sell", acct.qty[asset], t)
            return '{"action":"sell","pct":100}'
        return HOLD
    if diff * 10000 > slow * FAST_N * ENTRY_BP:
        spend = (acct.equity() * BUY_PCT) // 100
        waiting = sum(amt for (sd, amt, _) in acct.pending.values() if sd == "buy")
        if spend > 0 and spend <= acct.btc - waiting:
            acct.pending[asset] = ("buy", spend, t)
            return '{"action":"buy","pct":%d}' % BUY_PCT
    return HOLD


def main():
    """Answer every line on stdin with one decision line on stdout, flushed at
    once, until end of input. Nothing else is ever written to stdout."""
    acct = Account()
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(decide(acct, line) + "\n")
        out.flush()


main()
