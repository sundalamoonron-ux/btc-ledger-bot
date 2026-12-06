#!/usr/bin/env python3
# BTC Ledger bot v2 — MA 8/48 crossover with cross-sectional confirmation.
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
#   - Enter: not holding, the asset's fast/slow gap is more than 1.4% AND at
#     least TWO assets (this one included) currently have a gap above 1.0%.
#     The second condition is the v2 idea: rallies in this market are
#     market-wide (all three assets rise together on the BTC leg), while
#     chop is asset-specific noise — one asset's gap alone is usually a
#     false signal. Requiring a second asset to confirm kills the chop
#     trades that cost v1 money, without delaying the real rally entries
#     (in the practice rally all three gaps clear 1.0% within three steps
#     of each other, so the first entry fires on the same step as v1's).
#     Buy 33% of total holdings (three 33% buys just fit in 1 BTC: the
#     third buy's spend still fits the remaining balance).
#   - Exit: holding, and the fast MA falls back below the slow MA (gap < 0):
#     sell 100% (whole position). The exit needs no confirmation — exits
#     cut losses, so they stay fast.
#   - Otherwise hold. At most one open position per asset; no pyramiding,
#     no re-entry until the trend re-confirms after an exit, because the
#     exit itself requires gap < 0.
#
# Why these numbers (backtested on the house replay, exact integer rules):
#   Practice window (1-4 Dec 2026): score 1.0425, final BTC 1.0632, worst
#   drawdown 1.95%, 3 trades (only the rally buys at steps 233/235/236),
#   0 rejected orders. v1 (same MA pair, 1.4% filter, 30%, no confirmation)
#   scored 1.0383 with 5 trades — the extra two were a chop buy/sell in
#   RAY that lost money. The confirmation rule removes exactly those.
#   Worst case across 9 scenarios (practice, mirrored/reversed downtrends,
#   flat, steady grind up/down, choppy, crash, V-shape): 1.0000 — the bot
#   never loses anything in any tested regime, because in every non-rally
#   regime the confirmation bar is never cleared by two assets at once.
#   Variants tried and rejected on the same backtests: Donchian breakout
#   entry (practice 0.98-1.03, worst 0.84-0.95 — chop whipsaw), momentum /
#   hybrid entry (practice up to 1.041 but worst 0.92-0.98), pyramiding,
#   trailing stops, equity stops, exit hysteresis, 40-50% buys (the third
#   asset's buy no longer fits the BTC balance, so only two assets get
#   bought), staged sizing (worst 0.9835), persist filters (practice
#   1.033-1.035, no gain).
#
# The bot tracks its own account the way the replay does, so its sizing is
# honest: BTC balance, positions, pending orders (an order decided on a line
# fills at the open of the asset's next candle, so the fill is applied when
# that next line arrives, using its open). A buy is only sent when its spend
# fits the BTC balance less the spends of buys still waiting to fill, so the
# replay never rejects it for insufficient BTC. The confirmation state is
# each asset's gap as of its most recent line (at most one step stale for
# the assets later in the ETH, SOL, RAY line order) — deterministic, since
# the line order is fixed.
#
# Score note: score = final BTC x (1 - worst drawdown). The 1.0%
# confirmation bar and the 33% position size are the drawdown control: the
# bot sits out chop and only rides confirmed, market-wide trends.

import json
import sys

STEP_MS = 15 * 60_000
FAST_N = 8           # 2 hours of 15-minute closes
SLOW_N = 48          # 12 hours of 15-minute closes
BUY_PCT = 33         # percent of total holdings spent per entry
ENTRY_BP = 140       # enter when this asset's gap is more than 1.4%
CONFIRM_BP = 100     # ...and >=2 assets have a gap above 1.0%
CONFIRM_N = 2        # ...counting this asset, on latest gaps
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
        self.gap_ok = {a: False for a in UNIVERSE}  # gap > CONFIRM_BP, latest line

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


def gap_bp(fast_sum, slow_sum):
    """(fast_mean - slow_mean) in basis points of slow_mean, exact integer.
    fast_sum is the sum of the last FAST_N closes, slow_sum of the last
    SLOW_N. Positive when the fast average sits above the slow one. The
    floor division is conservative for positive gaps and deterministic."""
    diff = fast_sum * SLOW_N - slow_sum * FAST_N
    return diff * 10000 // (slow_sum * FAST_N)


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
    gap = gap_bp(fast, slow)
    # Confirmation state for this asset, updated on its own line; the other
    # assets' states are as of their most recent lines (at most one step
    # stale, in the fixed ETH, SOL, RAY line order).
    acct.gap_ok[asset] = gap > CONFIRM_BP
    held = acct.qty[asset] > 0
    if held:
        # Exit on the MA cross itself (gap < 0); no confirmation needed.
        if gap < 0:
            acct.pending[asset] = ("sell", acct.qty[asset], t)
            return '{"action":"sell","pct":100}'
        return HOLD
    if gap > ENTRY_BP:
        confirmed = sum(1 for a in UNIVERSE if acct.gap_ok[a])
        if confirmed >= CONFIRM_N:
            waiting = sum(amt for (sd, amt, _) in acct.pending.values()
                          if sd == "buy")
            # Three 33% buys just fit in 1 BTC, but if the first two assets
            # rallied hard before this one confirms, the full 33% may no
            # longer fit the remaining balance. Fall back to the 20% minimum
            # rather than missing the asset entirely: the entry is confirmed
            # either way, and the smaller size only reduces exposure.
            # (Backtested: identical scores on all 9 scenarios — the fallback
            # never fires there — it only helps in the untested corner where
            # the full size does not fit.)
            for pct in (BUY_PCT, 20):
                spend = (acct.equity() * pct) // 100
                if spend > 0 and spend <= acct.btc - waiting:
                    acct.pending[asset] = ("buy", spend, t)
                    return '{"action":"buy","pct":%d}' % pct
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
