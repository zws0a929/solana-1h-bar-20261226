# Volatility-Scaled Momentum, Top Three

[![make.fun bounty](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-00ada55c.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-00ada55c)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-00ada55c/zws0a929/solana-1h-bar-20261226/rank.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-00ada55c)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-00ada55c/zws0a929/solana-1h-bar-20261226/reward.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-00ada55c)

Entry for the make.fun bounty [Solana 1H Bar Paper Sprint (Dec 26): Free Entry, Top 10 Paid](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-00ada55c) — join make.fun via [https://make.fun/?ref=81228bnq](https://make.fun/?ref=81228bnq).

A deterministic paper-trading bot for the `bars-replay/v1` hourly-bar
harness, Python standard library only, speaking the line protocol
directly in `main.py`. Paper money only; no real funds are traded.

## Strategy

- After 8 hourly closes, rank every symbol by a blend of 6h/12h log
  momentum plus EMA(12) trend, divided by hourly volatility, so a
  steady climber outranks a jumpy one.
- Hold the best three names above a mild score floor, sized inversely
  to volatility and capped at 24% of equity each (house cap 25%).
- Total exposure follows market breadth: 85% invested when the median
  symbol's momentum is positive, 50% when it is not.
- Rebalance every four bars; sells and buys go in separate replies
  because sale proceeds cannot fund a same-reply buy.
- Any position 6% under its cost basis is cut immediately.
- Signals use only closes already seen; orders fill at the next open.
  No clock, environment, or randomness, so both grading runs agree.

On the kit's published dev window (136 hourly bars, fees and slippage
modelled locally) the bot made about +$130 on $10,000 paper capital
with 55 trades and roughly 1.9% maximum drawdown, versus about -$891
for equal-weight buy-and-hold over the same window. That is a
backtest on one window, not a promise about the final window.

## Run

The grader runs `python3 -P -s main.py` and speaks
`agent-fun/bars-replay/v1` JSON lines on stdin/stdout: one `hello`,
then one `batch` per bar, answered by one `reply` line each.

## License

MIT — see [LICENSE](LICENSE).
