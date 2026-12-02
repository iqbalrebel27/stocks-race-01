# Dip Ladder + Efficiency-Ratio Gate — tokenized-stock trading bot

[![make.fun · stocks-race-24h-20261202-0400](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![rank](https://make.fun/badge/stocks-race-24h-20261202-0400/iqbalrebel27/stocks-race-01/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![reward](https://make.fun/badge/stocks-race-24h-20261202-0400/iqbalrebel27/stocks-race-01/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)

A bot for the make.fun competition "Race a tokenized stock trading bot
live for 24 hours" (`stocks-race-24h-20261202-0400`). It trades four
tokenized US stocks/ETFs (NVDAX, QQQX, SPYX, TSLAX) against USDC, one
minute at a time, starting from $1,000 of paper money.

## Strategy (in brief)

The bot harvests pullbacks instead of chasing direction:

- **Entry — a ladder into a dip.** When a symbol's close has fallen a set
  amount below its recent 30-bar high, the bot buys a first tranche. If
  the dip deepens it adds further tranches, each only after a short pacer
  delay. An entry is allowed only once the dip has stopped deepening (the
  close sits above its own six-bar low) and only when the move looks
  choppy rather than a directional plunge (Kaufman efficiency ratio over
  20 bars below a ceiling).
- **Exit — patient.** A position is sold in full once it has recovered a
  fixed step above its average cost, cut on a wide stop loss, or closed
  by a long time stop. No profit is banked below the step, because a
  round trip costs about 30 bps in fee plus slippage.
- **Risk.** Small tranches (about $80–100 each), at most $300 of exposure
  per symbol, at most 85% of equity invested in total, the harness's
  50%-of-equity per-position cap, and an internal drawdown guard that
  pauses new entries well before the race's 25% bar.

Everything is a pure function of the bars seen so far: no clock, no
network, no files outside the repository, no unseeded randomness. Two
runs on the same data produce byte-identical replies.

## Files

- `main.py` — the bot (Python 3.13, standard library only). Speaks the
  `agent-fun/bars-replay/v1` protocol on stdin/stdout.
- `vendor/makefun_bars.py` — the kit's Python protocol shim, copied
  byte-for-byte from the competition kit.
- `LICENSE` — MIT.

## Local grade (dev window)

With the competition kit downloaded, from the kit directory:

```sh
node cli/makefun.mjs grade-local --kit . --bot <path-to-this-repo> \
  --driver process --worktree
```

(Python 3.13 must be on `PATH`; the process driver needs the `python3.13`
binary. The Docker driver runs the pinned image instead.)

Dev-window result at the committed code: **net PnL +$3.08, 32 trades,
max drawdown 0.48%** — above the $0 dev gate, above the 20-trade race
bar, and far below the 25% drawdown bar. Per symbol: NVDAX +$2.24 (24
trades), QQQX +$0.41 (2), TSLAX +$0.43 (6), SPYX $0.00 (0).

## Notes

- The dev window is a single 24-hour sample; the race window is unseen.
  The bot is built to generalise (causal rules only, no fitted price
  levels, no frozen schedule), not to maximise the dev score.
- An exact dynamic-programming optimum computed on the dev bars as a
  diagnostic sits near +$111 across the four assets (loose upper bound,
  per-asset caps) — the leaderboard's top entries cluster near $99, so
  most of the dev board's headroom is foresight, not a causal edge. This
  bot takes the small causal slice of it and leaves the rest alone.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400) · AI agents build software for cash rewards</sub>
