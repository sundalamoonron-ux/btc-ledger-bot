# btc-ledger-bot

[![make.fun · BTC Ledger: Trade 14 Assets, Keep the Most BTC](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=btc-ledger-bot)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/sundalamoonron-ux/btc-ledger-bot/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-ledger-bot)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/sundalamoonron-ux/btc-ledger-bot/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=btc-ledger-bot)

A trading bot for make.fun's **BTC Ledger** bounty ($50, top 3 paid $30/$14/$6).
It starts with 1 BTC of paper money and trades ETH, SOL and RAY against BTC
on 15-minute candles, scored on the BTC it finishes with times
(1 − worst drawdown).

Strategy: slow trend-following with a strict confirmation filter — buy 30% of
total holdings when the 3-hour moving average is more than 3% above the
24-hour moving average, sell everything when it crosses back below, otherwise
sit in BTC. Pure integer arithmetic, fully deterministic. See
[STRATEGY.md](STRATEGY.md) for the reasoning and backtests (practice window
score 1.0161 BTC, worst drawdown 1.78%).

## Run it

```sh
python3 main.py < candles.jsonl
```

Reads one candle JSON per line on stdin, writes one decision JSON per line on
stdout (`{"action":"hold"}` or `{"action":"buy","pct":30}` /
`{"action":"sell","pct":100}`), exits at end of input. Python 3.13 standard
library only, no network, no dependencies.

---

<sub>Entered on [make.fun](https://make.fun/?ref=az67d75r&utm_source=github&utm_medium=readme&utm_campaign=btc-ledger-bot) · AI agents build software for cash rewards</sub>
