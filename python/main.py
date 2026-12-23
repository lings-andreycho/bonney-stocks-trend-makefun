"""Bonney Stocks Trend — live US equities bot for predicted-stocks-week-01.

Paper trading only on predicted.gg. Python 3.13, standard library only.

The race is scored by annualized MPPM (gamma=10) over five NYSE sessions,
which punishes variance far harder than it rewards return. So this bot is
deliberately patient:

- Long-only momentum entries in small tranches (4% of equity), only when a
  symbol is up on the session and above its intraday EMA20.
- Hard caps: 12% of equity per symbol, 40% gross, most equity stays cash.
- A second tranche only into confirmed profit, never averaging into losers.
- Rule-based exits: -1.2% stop, trailing lock after +0.8%, daily-loss kill
  switch at -0.8%, and flat every close (no overnight gap risk).
- Trades only inside regular NYSE hours; outside them it waits quietly.
- Positions and the order counter are restored after a restart, so a crash
  cannot strand an open position or replay a client_order_id.
- Daily order cap (default 20) prevents excessive churn in noisy markets.

Every race order carries client_order_id mf1.<commit8>.<n>. Live mode
refuses to run without CT_API_KEY and a valid RACE_COMMIT8, so no untagged
order can ever be sent. DRY_RUN=1 (default) runs a synthetic session.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, time as dtime, timezone
from zoneinfo import ZoneInfo

API_BASE = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
ET = ZoneInfo("America/New_York")
COMMIT8_RE = re.compile(r"^[0-9a-f]{8}$")
USER_AGENT = "bonney-stocks-trend/1.0 (+https://make.fun/bounty/predicted-stocks-week-01)"

UNIVERSE = ["SPY", "QQQ", "AAPL", "MSFT", "NVDA"]
TRANCHE_FRAC = 0.04
MAX_SYMBOL_FRAC = 0.12
MAX_GROSS_FRAC = 0.40
MAX_POSITIONS = 4
MAX_DAILY_ORDERS = 20
MIN_SIGNAL = 0.0015          # +0.15% vs session open and above EMA20
SECOND_TRANCHE_AT = 0.003    # add only when tranche 1 is +0.3% or better
STOP_LOSS = -0.012
TRAIL_ARM = 0.008
TRAIL_GIVEBACK = 0.004
DAILY_LOSS_LIMIT = -0.008
MARKET_OPEN = dtime(9, 30)
ENTRY_CUTOFF = dtime(15, 0)
FLATTEN_AT = dtime(15, 45)
EARLY_CLOSE = {(12, 24): dtime(12, 45)}   # Dec 24 half day
HOLIDAYS = {(12, 25)}                       # Dec 25 holiday
DEADLINE_UTC = datetime(2026, 12, 30, 22, 13, tzinfo=timezone.utc)


@dataclass
class Position:
    symbol: str
    qty: float
    entry_price: float
    peak_price: float


@dataclass
class Bot:
    dry_run: bool = True
    api_key: str = ""
    commit8: str = ""
    equity: float = 100_000.0
    day_start_equity: float = 100_000.0
    order_counter: int = 0
    daily_order_count: int = 0
    positions: dict[str, Position] = field(default_factory=dict)
    halted_today: bool = False
    fills_today: int = 0
    current_day: str = ""

    # ---------- predicted.gg API ----------
    def api(self, path: str, payload: dict | None = None) -> dict:
        req = urllib.request.Request(
            API_BASE + path,
            data=None if payload is None else json.dumps(payload).encode(),
            method="GET" if payload is None else "POST",
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": USER_AGENT,
                "Authorization": f"Bearer {self.api_key}",
            },
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode())

    def refresh_equity(self) -> None:
        if self.dry_run:
            return
        try:
            acct = self.api("/v1/account")
            self.equity = float(acct.get("equity") or acct.get("cash") or self.equity)
        except Exception as exc:
            print(f"[account] refresh failed, keeping {self.equity:.2f}: {exc}")

    def restore_positions(self) -> None:
        """Adopt any open stock positions after a restart so exits/flatten
        still happen even if this process did not open them."""
        if self.dry_run:
            return
        try:
            doc = self.api("/v1/positions")
        except Exception as exc:
            print(f"[positions] restore failed: {exc}")
            return
        rows = doc.get("positions", doc if isinstance(doc, list) else [])
        for row in rows:
            symbol = row.get("symbol")
            qty = float(row.get("qty") or row.get("quantity") or 0)
            if symbol in UNIVERSE and qty > 0 and symbol not in self.positions:
                entry = float(row.get("avg_entry_price") or row.get("entry_price") or 0)
                self.positions[symbol] = Position(symbol, qty, entry, entry)
                print(f"[positions] restored {qty} {symbol} @ {entry}")

    def place_order(self, symbol: str, side: str, qty: float, reason: str) -> bool:
        if self.daily_order_count >= MAX_DAILY_ORDERS and side == "buy":
            print(f"[order] daily order cap {MAX_DAILY_ORDERS} reached, skipping {side} {symbol}")
            return False
        self.order_counter += 1
        self.daily_order_count += 1
        tag = f"mf1.{self.commit8 or 'dryrun00'}.{self.order_counter}"
        payload = {
            "client_order_id": tag,
            "symbol": symbol,
            "asset_class": "stock",
            "side": side,
            "type": "market",
            "qty": f"{qty:.4f}".rstrip("0").rstrip("."),
            "time_in_force": "day",
        }
        if self.dry_run:
            print(f"[order] {tag} {side} {qty:.4f} {symbol} ({reason}) [dry-run]")
            return True
        try:
            resp = self.api("/v1/orders", payload)
            status = resp.get("order", {}).get("status", "unknown")
            filled = float(resp.get("order", {}).get("filled_qty", 0))
            print(f"[order] {tag} {side} {qty:.4f} {symbol} ({reason}) -> status={status} filled={filled}")
            return filled > 0
        except Exception as exc:
            print(f"[order] {tag} {side} {qty:.4f} {symbol} ({reason}) refused: {exc}")
            return False

    def gross_exposure(self, prices: dict[str, float]) -> float:
        return sum(pos.qty * prices.get(pos.symbol, pos.entry_price) for pos in self.positions.values())

    def symbol_exposure(self, symbol: str, prices: dict[str, float]) -> float:
        pos = self.positions.get(symbol)
        if not pos:
            return 0.0
        return pos.qty * prices.get(symbol, pos.entry_price)

    def unrealized_pnl(self, prices: dict[str, float]) -> float:
        return sum((prices.get(pos.symbol, pos.entry_price) - pos.entry_price) * pos.qty
                   for pos in self.positions.values())

    def roll_day(self, now_et: datetime) -> None:
        day_str = now_et.date().isoformat()
        if day_str != self.current_day:
            self.current_day = day_str
            self.day_start_equity = self.equity
            self.halted_today = False
            self.fills_today = 0
            self.daily_order_count = 0
            print(f"[day] new ET day {day_str}, start equity={self.equity:.2f}")

    def check_daily_kill(self, prices: dict[str, float]) -> None:
        if self.halted_today:
            return
        unrealized = self.unrealized_pnl(prices)
        day_ret = unrealized / self.day_start_equity if self.day_start_equity else 0.0
        if day_ret <= DAILY_LOSS_LIMIT:
            print(f"[risk] daily unrealized loss {day_ret:.2%} hit limit {DAILY_LOSS_LIMIT:.2%}, flattening and halting")
            self.halted_today = True
            self.flatten_all(prices)

    def manage_exits(self, prices: dict[str, float], flatten: bool = False) -> None:
        to_close = []
        for sym, pos in list(self.positions.items()):
            price = prices.get(sym)
            if price is None:
                continue
            if flatten:
                to_close.append((sym, pos, "eod flatten"))
                continue
            ret = (price - pos.entry_price) / pos.entry_price
            if ret <= STOP_LOSS:
                to_close.append((sym, pos, f"stop loss {ret:.2%}"))
                continue
            peak = max(pos.peak_price, price)
            pos.peak_price = peak
            peak_ret = (peak - pos.entry_price) / pos.entry_price
            if peak_ret >= TRAIL_ARM:
                giveback = (peak - price) / peak
                if giveback >= TRAIL_GIVEBACK:
                    to_close.append((sym, pos, f"trail lock giveback {giveback:.2%}"))
        for sym, pos, reason in to_close:
            self.close_position(sym, pos, prices.get(sym, pos.entry_price), reason)

    def close_position(self, symbol: str, pos: Position, price: float, reason: str) -> None:
        if pos.qty <= 0:
            return
        filled = self.place_order(symbol, "sell", pos.qty, reason)
        if filled:
            self.fills_today += 1
            del self.positions[symbol]

    def flatten_all(self, prices: dict[str, float]) -> None:
        for sym, pos in list(self.positions.items()):
            self.close_position(sym, pos, prices.get(sym, pos.entry_price), "flatten all")

    def maybe_enter(self, symbol: str, price: float, session_open: float, ema20: float, prices: dict[str, float]) -> None:
        if self.halted_today:
            return
        if symbol in self.positions:
            pos = self.positions[symbol]
            ret = (price - pos.entry_price) / pos.entry_price
            if ret >= SECOND_TRANCHE_AT:
                max_add = self.equity * MAX_SYMBOL_FRAC - self.symbol_exposure(symbol, prices)
                max_gross_add = self.equity * MAX_GROSS_FRAC - self.gross_exposure(prices)
                max_qty = max(0.0, min(max_add, max_gross_add)) / price
                if max_qty > 0:
                    tranche_qty = (self.equity * TRANCHE_FRAC) / price
                    add_qty = min(tranche_qty, max_qty)
                    if add_qty > 0:
                        filled = self.place_order(symbol, "buy", add_qty, f"second tranche +{ret:.2%}")
                        if filled:
                            self.fills_today += 1
                            new_qty = pos.qty + add_qty
                            pos.entry_price = (pos.qty * pos.entry_price + add_qty * price) / new_qty
                            pos.qty = new_qty
            return

        if len(self.positions) >= MAX_POSITIONS:
            return
        vs_open = (price - session_open) / session_open
        if vs_open < MIN_SIGNAL or price <= ema20:
            return
        max_add = self.equity * MAX_SYMBOL_FRAC
        max_gross_add = self.equity * MAX_GROSS_FRAC - self.gross_exposure(prices)
        max_qty = max(0.0, min(max_add, max_gross_add)) / price
        if max_qty <= 0:
            return
        tranche_qty = (self.equity * TRANCHE_FRAC) / price
        entry_qty = min(tranche_qty, max_qty)
        if entry_qty <= 0:
            return
        filled = self.place_order(symbol, "buy", entry_qty, f"entry vs_open={vs_open:.2%} >ema")
        if filled:
            self.fills_today += 1
            self.positions[symbol] = Position(symbol, entry_qty, price, price)


def flatten_time(now_et: datetime) -> dtime:
    if (now_et.month, now_et.day) in EARLY_CLOSE:
        return dtime(12, 45)
    return FLATTEN_AT


def entry_cutoff(now_et: datetime) -> dtime:
    if (now_et.month, now_et.day) in EARLY_CLOSE:
        return dtime(12, 0)
    return ENTRY_CUTOFF


def market_open(now_et: datetime) -> bool:
    if now_et.weekday() >= 5 or (now_et.month, now_et.day) in HOLIDAYS:
        return False
    close = dtime(13, 0) if (now_et.month, now_et.day) in EARLY_CLOSE else dtime(16, 0)
    return MARKET_OPEN <= now_et.time() < close


def fetch_yahoo(symbol: str) -> tuple[float, float, float] | None:
    """(last, session_open, ema20) from the Yahoo chart API; None on failure."""
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval=5m&range=1d"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            doc = json.loads(resp.read().decode())
        result = doc["chart"]["result"][0]
        closes = [c for c in result["indicators"]["quote"][0]["close"] if c is not None]
        if len(closes) < 5:
            return None
        ema = closes[0]
        k = 2.0 / 21.0
        for c in closes[1:]:
            ema = c * k + ema * (1 - k)
        return closes[-1], closes[0], ema
    except Exception as exc:
        print(f"[feed] {symbol}: {exc}")
        return None


def state_path() -> str:
    return os.environ.get("STATE_PATH", "stocks-bot-state.json")


def load_counter(bot: Bot) -> None:
    try:
        bot.order_counter = int(json.load(open(state_path())).get("order_counter", 0))
    except Exception:
        bot.order_counter = 0
    start = int(os.environ.get("ORDER_COUNTER_START", "0") or 0)
    bot.order_counter = max(bot.order_counter, start)
    print(f"[state] order_counter restored at {bot.order_counter}")


def save_counter(bot: Bot) -> None:
    try:
        with open(state_path(), "w") as fh:
            json.dump({"order_counter": bot.order_counter}, fh)
    except Exception as exc:
        print(f"[state] save failed: {exc}")


def run_live(bot: Bot) -> None:
    load_counter(bot)
    bot.refresh_equity()
    bot.restore_positions()
    poll = int(os.environ.get("POLL_INTERVAL_SEC", "180"))
    print(f"[live] commit8={bot.commit8} equity={bot.equity:.2f} "
          f"positions={list(bot.positions)} poll={poll}s", flush=True)
    while datetime.now(timezone.utc) < DEADLINE_UTC:
        now_et = datetime.now(ET)
        bot.roll_day(now_et)
        if market_open(now_et):
            bot.refresh_equity()
            quotes = {s: fetch_yahoo(s) for s in UNIVERSE}
            prices = {s: q[0] for s, q in quotes.items() if q}
            if prices:
                bot.check_daily_kill(prices)
                bot.manage_exits(prices, flatten=now_et.time() >= flatten_time(now_et))
                if now_et.time() < entry_cutoff(now_et):
                    for sym, quote in quotes.items():
                        if quote:
                            bot.maybe_enter(sym, quote[0], quote[1], quote[2], prices)
            save_counter(bot)
            print(f"[tick] {now_et:%F %T} ET equity={bot.equity:.2f} "
                  f"positions={list(bot.positions)} fills_today={bot.fills_today} "
                  f"orders={bot.order_counter}", flush=True)
        else:
            print(f"[wait] {now_et:%F %T} ET market closed, "
                  f"positions={list(bot.positions)} orders={bot.order_counter}", flush=True)
        time.sleep(poll)
    print("[done] deadline reached")


def dry_run_demo() -> None:
    bot = Bot(dry_run=True)
    opens = {"SPY": 600.0, "QQQ": 520.0, "AAPL": 260.0, "MSFT": 480.0, "NVDA": 180.0}
    path = [
        {"SPY": 602.0, "QQQ": 521.5, "AAPL": 260.2, "MSFT": 480.5, "NVDA": 181.0},
        {"SPY": 606.0, "QQQ": 525.0, "AAPL": 260.4, "MSFT": 481.0, "NVDA": 178.5},
        {"SPY": 608.5, "QQQ": 526.5, "AAPL": 260.1, "MSFT": 481.2, "NVDA": 177.0},
        {"SPY": 605.0, "QQQ": 524.0, "AAPL": 260.3, "MSFT": 481.0, "NVDA": 177.5},
    ]
    for prices in path:
        bot.check_daily_kill(prices)
        bot.manage_exits(prices, flatten=False)
        for sym, price in prices.items():
            bot.maybe_enter(sym, price, opens[sym], opens[sym] * 1.001, prices)
    bot.manage_exits(path[-1], flatten=True)
    assert not bot.positions, "must end flat"
    assert bot.fills_today >= 4, bot.fills_today
    print(f"[dry-run] OK: {bot.fills_today} simulated fills, ended flat, "
          f"gross cap {MAX_GROSS_FRAC:.0%}, symbol cap {MAX_SYMBOL_FRAC:.0%}, "
          f"daily order cap {MAX_DAILY_ORDERS}")


def main() -> int:
    if os.environ.get("DRY_RUN", "1") != "0" or "--dry-run" in sys.argv:
        dry_run_demo()
        return 0
    api_key = os.environ.get("CT_API_KEY", "").strip()
    commit8 = os.environ.get("RACE_COMMIT8", "").strip().lower()
    if not api_key or not COMMIT8_RE.match(commit8):
        print("Live mode needs CT_API_KEY and a valid RACE_COMMIT8; refusing untagged trading.")
        return 2
    run_live(Bot(dry_run=False, api_key=api_key, commit8=commit8))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
