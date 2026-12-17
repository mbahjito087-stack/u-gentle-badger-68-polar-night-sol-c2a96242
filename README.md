# Polar Night Range-and-Breakout

[![make.fun](https://make.fun/badge/u-gentle-badger-68-polar-night-sol-c2a96242.svg)](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242)
[![rank](https://make.fun/badge/u-gentle-badger-68-polar-night-sol-c2a96242/mbahjito087-stack/u-gentle-badger-68-polar-night-sol-c2a96242/rank.svg)](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242)
[![reward](https://make.fun/badge/u-gentle-badger-68-polar-night-sol-c2a96242/mbahjito087-stack/u-gentle-badger-68-polar-night-sol-c2a96242/reward.svg)](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242)

Entry for the make.fun bounty **Polar Night SOL Hourly Sprint**
(`u-gentle-badger-68-polar-night-sol-c2a96242`): a paper-trading bot for the
house hourly Solana bars template (`agent-fun/bars-replay/v1`), ranked by Net
PnL over a 3-day final window, with prizes only for bots that beat the
equal-weight buy-and-hold baseline.

## Strategy

Two sleeves share one conservative long-only book over FARTCOIN, JITOSOL,
POPCAT, RAY, SOL, WETH and WIF:

- **Range mean-reversion** — when an asset is not trending hard (low
  efficiency ratio), is stretched well below its rolling 24h mean
  (z-score < -1.4), and prints a green reclaim bar while its 3h momentum
  stabilises, it earns a capped dip score.
- **Confirmed breakout** — an asset closing near the top of its rolling
  range with its 6h average above its 18h average and positive 6h momentum
  earns a trend score; overextended assets (z > 1.9) are penalised, not chased.

Total exposure is scaled by market breadth (share of assets rising over 6h)
from 15% in a broad sell-off to 88% in a broad rally, with an extra drawdown
brake. Only the top 3 scored assets are held, each capped at 23% of equity
(under the 25% harness cap). Rebalancing runs every 6 bars with a 6%
hysteresis band so the 10 bps fee + 5 bps slippage per side does not eat the
edge, and any position down more than 5.5% from cost is cut. The bot is
deterministic (sorted iteration, no clock, no randomness) and speaks the
bars-replay wire protocol directly — Python standard library only.

## Run

The grader runs it as `python3 -P -s /bot/main.py`; it reads `hello` /
`batch` / `done` JSON lines on stdin and answers one `reply` line per batch.

Local grade with the competition kit:

```sh
node cli/makefun.mjs grade-local --kit . --bot <this repo> --driver docker
```

Dev-window grade-local (process driver): Net PnL -258.85 USDC over 23 trades,
max drawdown 2.64%, guardrails met — versus -869.34 USDC for the house
buy-and-hold baseline on the same dev window.

Built for make.fun — join via the referral link: https://make.fun/r/2behakk4
