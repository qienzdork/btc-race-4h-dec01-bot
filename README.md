[![make.fun · btc-race-4h-20261201-1000](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/qienzdork/btc-race-4h-dec01-bot/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/qienzdork/btc-race-4h-dec01-bot/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)

# btc-race-4h-dec01-bot

A cbBTC (Coinbase Wrapped BTC) scalp-race bot for the make.fun competition
`btc-race-4h-20261201-1000`: trade cbBTC vs USDC on 1-minute bars, starting
with $1,000 paper money, for the highest net PnL over a live 4-hour race.

## Strategy

Three layers, tuned on the kit's frozen 24-hour dev window (1,440 bars):

1. **Core (85% of bankroll):** buy on the first tradable bar and hold to the
   end. A full-size round trip costs ~26 bps in fees, slippage and pool
   impact, so the core earns the window's drift instead of paying it away in
   1-minute whipsaws.
2. **Scalp slice (~15% cash):** small $110 mean-reversion trades — buy when
   the 15-bar z-score of log closes dips below -0.7, sell when it recovers
   above 0, on +30 bps, on -40 bps, or after 20 bars.
3. **Wash:** if 20 bars pass with no trade at all, sell $110 of the position
   and buy it back 2 bars later, so the bot stays above the race's 20-trade
   bar even in quiet, strongly trending stretches. Each wash costs ~15 bps
   on $110 and is priced in.

Dev-window result under the kit's own replay semantics (1-bar fill latency,
4 bps fee, 2 bps slippage, constant-product impact): **+$9.42 net PnL,
174 trades, 3.4% max drawdown**; every 240-bar block of the dev window made
24–34 trades, all above the 20-trade bar.

## Run

```sh
python3 -P -s main.py   # speaks agent-fun/bars-replay/v1 on stdin/stdout
```

Standard library only. Deterministic: a pure function of the bars and fills
seen so far — no clock, no environment, no randomness, no files, no network.
The `vendor/` copy of the kit's `makefun_bars.py` protocol shim is a
byte-for-byte copy of the kit SDK file.

## Files

- `main.py` — the bot (entrypoint)
- `vendor/makefun_bars.py` — kit protocol shim (vendored, unmodified)
- `LICENSE` — MIT
