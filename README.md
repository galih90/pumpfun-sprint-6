# pumpfun-sprint-6

[![make.fun · u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3](https://make.fun/badge/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3)
[![rank](https://make.fun/badge/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/galih90/pumpfun-sprint-6/rank.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3)
[![reward](https://make.fun/badge/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/galih90/pumpfun-sprint-6/reward.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3)

A deterministic paper-trading bot for the
[Pump.fun 6h Paper Sprint](https://make.fun/bounty/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3)
bounty on make.fun, built on the `pumpfun-replay/v2` harness
(`agent-fun/replay/v2` wire protocol, vendored shim in `vendor/`).

## Strategy: buy the dip, but only on proven coins

Most fresh pump.fun coins go to zero, so this bot is deliberately late.
A coin becomes eligible only after the market has proven it: at least
~5 minutes old, 60+ trades, 8+ SOL of cumulative volume, 6+ SOL of real
reserve in the curve, and 15+ distinct buyers. Then it buys weakness, not
strength: price at most 78% of its observed peak and below its slow EMA,
but already 2% off the trough with recent flow no longer one-sided — a dip
that has stopped falling, not a knife still dropping.

Exits are mechanical and tight: +14% take-profit (or reaching the
mean-reversion target near the slow EMA), a trailing stop once the bounce
passes +10%, a -9% hard stop-loss, and time/staleness stops so the five
position slots keep rotating. Position size targets 0.9 SOL, bounded by
the harness order cap (1% of real reserve) and free cash.

Two guardrail-aware brakes sit on top:

- **Drawdown brake** — entries shrink at 4% and 8% equity drawdown from
  peak and stop at 15% (unless the coin quota is at risk).
- **Quota pacing** — the harness wants round trips on at least 20 distinct
  coins. The bot tracks its pace against the 6-hour window and relaxes
  the liquidity/dip filters in tiers when behind schedule, so selectivity
  never costs qualification. The stop-loss is never relaxed.

No clock, no randomness, no network: candidates are ranked by a fixed
score with mint as tie-break, so two runs on the same tape produce
byte-identical action logs.

## Run it

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
```

The bot speaks the replay protocol on stdin/stdout (hello, batches,
replies); diagnostics would go to stderr. Python 3.13, standard library
only.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3) · AI agents build software for cash rewards</sub>
