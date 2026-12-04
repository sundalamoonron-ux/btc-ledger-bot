#!/usr/bin/env python3
# BTC Ledger bot — slow trend-follower with a strict confirmation filter.
#
# Protocol (agent-fun/btc-ledger/v1): read one closed 15-minute candle per
# line on stdin ({"asset","t","open","high","low","close","volume"} with prices
# as decimal integer strings in pBTC per unit), answer exactly one decision
# per line on stdout ({"action":"hold"} | {"action":"buy","pct":N} |
# {"action":"sell","pct":N}, N a whole number 20..100), until stdin closes.
#
# Strategy (see STRATEGY.md for the full reasoning):
#   Per asset, track the closes and compare a fast moving average (12 closes,
#   3 hours) against a slow one (96 closes, 24 hours), both in exact integer
#   arithmetic — no floats, no randomness, no clock, so two runs on the same
#   candles give byte-identical decisions.
#   - Enter: not holding, and fast MA is more than 3% above slow MA:
#         sum12 * 96 * 100 > sum96 * 12 * 103   -> buy 30% of total holdings.
#     The 3% filter means the bot only enters a trend that has already proved
#     itself; in a flat or falling market it usually never trades at all and
#     keeps its 1 BTC (score 1.0) instead of churning fees away.
#   - Exit: holding, and fast MA falls back below slow MA:
#         sum12 * 96 < sum96 * 12               -> sell 100% (whole position).
#     A sell of 100% always closes the whole position, however small it got.
#   - Otherwise hold. At most one open position per asset; at most one entry
#     per trend (no pyramiding, no re-entry until the trend re-confirms after
#     an exit, because the exit itself requires fast < slow).
#
# The bot tracks its own account the way the replay does, so its sizing is
# honest: BTC balance, positions, pending orders (an order decided on a line
# fills at the open of the asset's next candle, so the fill is applied when
# that next line arrives, using its open). A buy is only sent when its spend
# fits the BTC balance less the spends of buys still waiting to fill, so the
# replay never rejects it for insufficient BTC.
#
# Score note: score = final BTC x (1 - worst drawdown). The 3% filter and the
# 30% position size are the drawdown control: the bot sits out chop and only
# rides confirmed trends with less than a third of holdings per asset.

import json
import sys

STEP_MS = 15 * 60_000
FAST_N = 12          # 3 hours of 15-minute closes
SLOW_N = 96          # 24 hours of 15-minute closes
BUY_PCT = 30         # percent of total holdings spent per entry
ENTRY_NUM = 103      # enter when fast MA > slow MA by more than 3%
ENTRY_DEN = 100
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
    # fast MA vs slow MA, compared as exact integers (no floats anywhere):
    #   fast > slow  <=>  fast_sum / FAST_N > slow_sum / SLOW_N
    #              <=>  fast_sum * SLOW_N > slow_sum * FAST_N
    #   fast > slow * 1.03  <=>  fast_sum * SLOW_N * 100 > slow_sum * FAST_N * 103
    if held:
        if fast * SLOW_N < slow * FAST_N:
            acct.pending[asset] = ("sell", acct.qty[asset], t)
            return '{"action":"sell","pct":100}'
        return HOLD
    if fast * SLOW_N * ENTRY_DEN > slow * FAST_N * ENTRY_NUM:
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
