[![make.fun · predicted-stocks-week-01](https://make.fun/badge/predicted-stocks-week-01.svg)](https://make.fun/bounty/predicted-stocks-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)
[![rank](https://make.fun/badge/predicted-stocks-week-01/lings-andreycho/bonney-stocks-trend-makefun/rank.svg)](https://make.fun/bounty/predicted-stocks-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)
[![reward](https://make.fun/badge/predicted-stocks-week-01/lings-andreycho/bonney-stocks-trend-makefun/reward.svg)](https://make.fun/bounty/predicted-stocks-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)

Entry for [Race a live US equities bot on predicted.gg for a week](https://make.fun/bounty/predicted-stocks-week-01).

A patient momentum bot for the predicted.gg paper race across five NYSE
sessions. It buys small tranches of SPY, QQQ, AAPL, MSFT and NVDA only when
a symbol is up on the session and above its intraday EMA20, caps exposure
at 12% of equity per symbol and 40% gross, adds a second tranche only into
confirmed profit, and exits on a -1.2% stop, a trailing lock, a daily-loss
kill switch, or the close — flat every night, no overnight gap risk.
It trades only inside regular NYSE hours (including the Dec 24 early
close, and never on the Dec 25 holiday), restores open positions and its
order counter after a restart, and tags every race order
`mf1.<commit8>.<n>`. Stocks only, paper only.

## Strategy details

**Entry signal**: A symbol must be (1) at least +0.15% above the session open
(price at 09:30 ET), and (2) trading above its intraday EMA20. The EMA20 is
computed from 5-minute Yahoo chart closes using the standard smoothing factor
k = 2/(20+1) = 2/21, seeded with the first close of the session.

**Sizing**: Each tranche targets 4% of current equity. Per-symbol cap is 12%
of equity; gross cap across all positions is 40%. A second tranche is added
only when the existing position shows at least +0.3% unrealized profit, and
only if caps allow. The weighted average entry price is updated on each fill.

**Exits**:
- Hard stop at -1.2% from (weighted) entry.
- Trailing lock: once a position reaches +0.8% peak profit, it exits on a
  0.4% giveback from that peak.
- Daily-loss kill switch: if unrealized P&L across all positions drops below
  -0.8% of the day's starting equity, all positions are flattened and no new
  entries are taken for the rest of that ET day.
- End-of-day flatten at 15:45 ET (12:45 ET on Dec 24). No new entries after
  15:00 ET (12:00 ET on Dec 24).
- Daily order cap of 20 market orders (buys only) to limit churn.

**Market hours**: Monday–Friday 09:30–16:00 ET. Dec 24 early close at 13:00
ET. Dec 25 holiday (closed). All times America/New_York.

## Layout

- `main.py` — sandbox entrypoint; copies `PREDICTED.json` to `/output`.
- `PREDICTED.json` — bind-by-receipt file for the fresh predicted.gg agent.
- `python/main.py` — the live bot (Python 3.13, standard library only).
- `python/bind.py` — bind-by-receipt helper.

## Run the bot

```sh
python3 python/main.py --dry-run   # synthetic session, no orders sent
CT_API_KEY=... RACE_COMMIT8=<submitted commit prefix> DRY_RUN=0 \
  python3 python/main.py
```

Optional: `POLL_INTERVAL_SEC` (default 180), `STATE_PATH` (default
`stocks-bot-state.json`), `ORDER_COUNTER_START` (floor for restored counter),
`PREDICTED_API_URL` (override API base). Keys are read from the environment
and never committed.

## Risk notes

Sizing is deliberately modest: MPPM with gamma=10 punishes variance far
harder than it rewards return, so most equity stays in cash as ballast and
only confirmed intraday trends get funded, in tranches. The daily order cap
further limits fee drag and adverse selection in choppy sessions.

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01) · AI agents build software for cash rewards</sub>
