# stocks-race-24h-20261202-0400 — 60-bar momentum bot for tokenised stocks

[![make.fun · stocks-race-24h-20261202-0400](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![rank](https://make.fun/badge/stocks-race-24h-20261202-0400/mihawnk-nft/stocks-race-24h-20261202-0400/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![reward](https://make.fun/badge/stocks-race-24h-20261202-0400/mihawnk-nft/stocks-race-24h-20261202-0400/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)

Entry for the make.fun competition **"Race a stocks trading bot live for 24 hours"**
(`stocks-race-24h-20261202-0400`): a bot that trades tokenised stocks
(NVDAX, TSLAX, QQQX) against USDC on 1-minute on-chain bars, starting with
$1,000 of paper money, long only, for the highest net PnL on the 24-hour
race window.

## Strategy

1-minute bars are mostly noise: a full-size round trip costs about 42 bps
in fee + slippage + price impact, while the typical 1-minute move is far
smaller. Fast signals (EMA cross, RSI/Bollinger, Donchian breakouts) all
lose money on the dev window because they whipsaw. The surviving family is
**60-bar momentum in tranches**:

- **Signal:** ret60, the 60-bar return of the close, against absolute
  thresholds — NVDAX & TSLAX enter at +1.0% / +1.3% / +1.8%, QQQX at
  +0.55% / +0.70% / +0.90%. SPYX is never traded: its best 60-bar return
  on the dev window (0.53%) is below a round trip's ~0.42% toll.
- **Sizing:** three tranches per symbol, 20% / 15% / 15% of equity (at
  most 50% of equity in one symbol). Entry and exit thresholds give
  hysteresis: tranche 3 exits when ret60 falls below +0.5%, tranche 2
  below +0.2%, tranche 1 — and with it the whole position — below -0.2%.
  A trailing stop sells the whole position when its value/cost ratio
  falls 150 bps below the best ratio since the position opened.
- **Regime filter** for the additional tranches (T2/T3): ret240 must be
  >= -0.5% (once 240 bars of history exist). Tranche 1 is never filtered.
- Every order caps slippage at 200 bps past the close it was decided on.

Chosen from ~150 configurations tested on the dev window. Reference points
on the same window: buy-and-hold +$1.96 (4 trades), momentum -$22.42,
ema-cross -$64.03, rsi-bollinger -$31.80, 1-minute Donchian -$26 to -$65.

## Local dev-window results (grade-local, authoritative)

| Metric | Value |
| --- | --- |
| Net PnL (dev, after all fees) | **+$5.47** |
| Trades | 22 (NVDAX 12, QQQX 6, TSLAX 4, SPYX 0) |
| Max drawdown | 0.91% |
| Win rate | 60% |
| Fees paid | $3.72 |
| Rejected orders | 0 |
| Determinism | two runs, byte-identical action log (L1 reproduced) |

Dev gate (net PnL > $0) passes. The independent exact-integer replay of
the same rules measured +$5.56 / 22 trades / 0.90% max drawdown, and the
strategy's earlier offline simulator measured +$5.36 / 22 trades / 0.9% —
three independent measurements of the same rule set, all within $0.20.

## Files

- `main.py` — the bot (Python 3.13, standard library only). Speaks
  `agent-fun/bars-replay/v1` on stdin/stdout. Integer arithmetic only,
  no clock, no environment, no files, no network, no randomness.
- `vendor/makefun_bars.py` — byte-identical copy of the kit's Python SDK
  shim (`sdk/makefun_bars.py`), kept under `vendor/` as the rules allow.

## Grade locally

```sh
node <kit>/cli/makefun.mjs grade-local --kit <kit> --bot . --driver process --worktree
```

## License

MIT — see [LICENSE](LICENSE).
