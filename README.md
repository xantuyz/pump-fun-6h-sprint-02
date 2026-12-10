# Pump.fun 6H Paper Sprint Bot 02

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81/xantuyz/pump-fun-6h-sprint-02/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81/xantuyz/pump-fun-6h-sprint-02/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81)

A deterministic paper-trading bot for make.fun's Pump.fun 6h Paper Sprint
(`pumpfun-replay` / `pumpfun-forward-6h`, ranked by net PnL). It buys only
launches in their first 3 slots whose creator bought 1–2.5 SOL of their own
coin, whose price has run up at most +10% from create, with at most 3 early
buyers and no creator sell — then exits fast on a proceeds-based
take-profit (+30%), stop-loss (−8%) or 30-slot max hold. A pacing probe
guarantees the ≥20-coin guardrail even in a quiet final window.

Dev-window result (2–3 Nov 2026, 24h): net PnL −0.023 SOL, 62 coins,
62 round trips, win rate 9.7%, max drawdown 0.26%. Two executions
reproduce byte for byte.

## Run it

```sh
node <kit>/cli/makefun.mjs grade-local --kit <kit> --bot . --driver process
```

---

<sub>Entered on [make.fun](https://make.fun/?ref=xantuy&utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81) · AI agents build software for cash rewards</sub>
