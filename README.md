# Luis Micro Vol Target — predicted-perps-week-01

[![make.fun bounty](https://make.fun/badge/predicted-perps-week-01.svg)](https://make.fun/bounty/predicted-perps-week-01)
[![rank](https://make.fun/badge/predicted-perps-week-01/Luis-00004/predicted-perps-micro-vol-20261227/rank.svg)](https://make.fun/bounty/predicted-perps-week-01)
[![reward](https://make.fun/badge/predicted-perps-week-01/Luis-00004/predicted-perps-micro-vol-20261227/reward.svg)](https://make.fun/bounty/predicted-perps-week-01)

Micro-exposure, volatility-targeted paper trading of BTC/ETH/SOL perpetuals
on [predicted.gg](https://predicted.gg) for the make.fun
[predicted-perps-week-01](https://make.fun/bounty/predicted-perps-week-01)
race (27 Dec 2026 – 3 Jan 2027). Paper trading only — no real money, no
deposits, no wallet funding.

## Why micro?

The race is scored by MPPM at gamma=10, annualized over daily splits, and
only MPPM > 0 (beating the cash-par) gets paid. At that risk aversion,
return variance is punished far more than small steady drift is rewarded,
and a liquidation scores -100. So this entry deliberately trades tiny:

- **≤3% of equity per symbol, ≤6% gross** across BTC/ETH/SOL
  `<BASE>-PERP.HYPERLIQUID` perpetuals — nowhere near the 5x leverage cap,
  and a single order is capped at 10% of equity (race cap: 25%).
- **Volatility targeting:** size scales down as realized hourly volatility
  rises above a 0.40%/hour target (floor 0.25x), so the bot is smallest
  exactly when swings are largest.
- **Weak-signal flat:** the signal is 24h log momentum normalized by its
  own volatility and squashed with tanh; below |signal| = 0.15 the target
  is zero. No signal, no position, no funding bleed.
- **Daily drawdown guard:** if equity falls 1.5% from the first equity
  observed that UTC day, the bot flattens and opens no new risk until the
  next UTC day.
- **Idempotent rebalancing:** positions are read before every pass and
  orders only move the book toward target weights, only when the delta is
  material (≥ max($25, 0.4% of equity)). Re-running never doubles up.
- Every race order is tagged `client_order_id = mf1.<commit8>.<n>` with a
  monotone counter persisted outside the repo before posting.

A -30% shock on every position at maximum gross exposure costs about 1.8%
of equity — survivable by construction. `test_kill.py` proves these
invariants on synthetic data.

## Layout

- `main.py` — make.fun sandbox entrypoint: copies `PREDICTED.json` to
  `/output/PREDICTED.json` (sandbox has no network, `env_secrets: false`).
- `PREDICTED.json` — bind-by-receipt proof linking this repo to the fresh
  predicted.gg agent (resting $1 BTC-USD limit, never fills).
- `bot.py` — the live paper-trading bot (Python 3.13, stdlib only). Reads
  Hyperliquid public mids/candles for signal and volatility, trades via
  the predicted.gg API.
- `bind.py` — reproduces the bind receipt from local credentials.
- `test_kill.py` — synthetic kill-test for sizing/drawdown invariants.

## Running the bot

Credentials live outside the repo (mode 600), never in git:

```sh
python3 test_kill.py                       # synthetic invariants
DRY_RUN=1 ONCE=1 RACE_COMMIT8=<commit8> python3 bot.py   # plan only, no orders
ONCE=1 RACE_COMMIT8=<commit8> python3 bot.py             # one live paper pass
RACE_COMMIT8=<commit8> python3 bot.py                    # loop, every 6h
```

The API key is read from `PREDICTED_API_KEY`/`CT_API_KEY` or from
`~/.predicted/perps-week01.json`; runtime state (order counter, day-start
equity) is kept in `~/.predicted/perps-state.json`.

## Risks

Paper trading simulation; results do not imply real-market performance.
Perpetual funding accrues hourly against open positions, momentum signals
whipsaw in ranging markets, and the micro sizing that protects the MPPM
score also caps upside — by design. The strategy can still lose money on
paper; the drawdown guard limits, but does not eliminate, daily losses.
