"""A V3 venue account: Jev's choices executed with that venue's costs, partial sells and adds included.

Each hour `ts`, in order:
1. `mark`: every coin logged that hour is valued at its candle close, and a held
   coin's best and worst price since its first buy take in the candle's range.
2. `view`: what Jev is shown for a coin (the same fields as V2).
3. `apply`: the hour's answers are executed. Every `sell` fills first, for
   `sell_size` of the position. Then every `buy` and `add`, the most probable
   action first, for `entry_size` / `add_size` of the equity after the sells,
   each cut to the cash left. `wait`, `hold`, an abstain or an error does nothing.

A fill is at the row's `fill.price` (the venue's mid when Jev was asked) or
the candle's close, moved by `fill.half_spread_bps` against the trade, and pays
`fill.fee_bps` on its notional. Adding raises the quantity and moves the
average buy price; a sell realizes its share of the position at that average
and carries its share of the buy fees.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from ..decision.agent import View
from ..forward.agent import by_hour
from .prompt import level_value
from .settings import BUY_LEVELS, SELL_LEVELS

_ALL = 0.999   # a sell of at least this share of a position closes it


def _num(v) -> float | None:
    return None if v is None else float(v)


def action(row: dict) -> tuple[str | None, str | None, float, float]:
    """(question, action, its probability, size) for an answered row; size is a share of equity
    for buy/add and of the position for sell. (question, None, 0, 0) when there is nothing to do."""
    q = row.get("question")
    if row.get("status") != "answered" or q not in ("entry", "manage"):
        return q, None, 0.0, 0.0
    ans = row.get("answers") or {}
    a = ans.get(q) or {}
    pick = a.get("choice")
    p = float((a.get("probabilities") or {}).get(pick, 0.0))
    size_q, levels = {"buy": ("entry_size", BUY_LEVELS), "add": ("add_size", BUY_LEVELS),
                      "sell": ("sell_size", SELL_LEVELS)}.get(pick, (None, None))
    if size_q is None:
        return q, pick, p, 0.0
    score = (ans.get(size_q) or {}).get("score")
    if score is None:
        return q, None, 0.0, 0.0   # the size is missing: do nothing rather than guess
    return q, pick, p, level_value(levels, float(score))


@dataclass
class Position:
    qty: float
    avg_price: float       # average fill price of the buys, spread included, fees not
    buy_fees: float        # buy fees not yet carried by a sell
    first_ts: int          # the first buy's candle
    best: float
    worst: float


@dataclass
class Account:
    venue: str
    tf_ms: int
    cash: float
    min_order_usd: float = 1.0
    positions: dict[str, Position] = field(default_factory=dict)
    marks: dict[str, float] = field(default_factory=dict)
    trades: list[dict] = field(default_factory=list)
    actions: list[dict] = field(default_factory=list)
    curve: list[dict] = field(default_factory=list)
    traded_usd: float = 0.0   # notional bought and sold, for turnover
    fees_usd: float = 0.0
    last_ts: int | None = None

    @classmethod
    def new(cls, venue: str, v3_cfg, tf_ms: int) -> "Account":
        return cls(venue, tf_ms, cash=v3_cfg.initial_equity, min_order_usd=v3_cfg.min_order_usd)

    # -- valuation

    def equity(self) -> float:
        return self.cash + sum(p.qty * self.marks.get(s, p.avg_price) for s, p in self.positions.items())

    def mark(self, rows: list[dict]) -> None:
        for r in rows:
            if r.get("close") is None:
                continue
            sym, close = r["symbol"], float(r["close"])
            self.marks[sym] = close
            p = self.positions.get(sym)
            if p is not None and r["candle_ts"] > p.first_ts:
                p.best = max(p.best, _num(r.get("high")) or close, close)
                p.worst = min(p.worst, _num(r.get("low")) or close, close)

    def view(self, sym: str, ts: int) -> View:
        eq = self.equity()
        account = {"cash_pct_of_equity": round(self.cash / eq * 100, 1) if eq > 0 else 0.0,
                   "assets_held": len(self.positions)}
        p = self.positions.get(sym)
        if p is None:
            return View(account, None)
        px = self.marks.get(sym, p.avg_price)
        ret = lambda x: round((x / p.avg_price - 1) * 100, 2)  # noqa: E731
        return View(account, {
            "hours_held": (ts - p.first_ts) // self.tf_ms,
            "return_since_buy_pct": ret(px),
            "best_since_buy_pct": ret(max(p.best, px)),
            "worst_since_buy_pct": ret(min(p.worst, px)),
            "share_of_equity_pct": round(p.qty * px / eq * 100, 1) if eq > 0 else 0.0,
        })

    # -- execution

    @staticmethod
    def _fill(row: dict) -> tuple[float, float, float]:
        """(mid, half-spread as a fraction, fee as a fraction) for this row's fill."""
        f = row.get("fill") or {}
        mid = _num(f.get("price")) or float(row["close"])
        return mid, float(f.get("half_spread_bps") or 0) / 10_000, float(f.get("fee_bps") or 0) / 10_000

    def _sell(self, row: dict, frac: float) -> dict:
        sym, ts = row["symbol"], row["candle_ts"]
        p = self.positions[sym]
        mid, hs, fee_rate = self._fill(row)
        frac = 1.0 if frac >= _ALL else frac
        qty = p.qty * frac
        px = mid * (1 - hs)
        proceeds = qty * px
        fee = proceeds * fee_rate
        carried = p.buy_fees * frac
        pnl = qty * (px - p.avg_price) - fee - carried
        self.cash += proceeds - fee
        self.traded_usd += proceeds
        self.fees_usd += fee
        p.qty -= qty
        p.buy_fees -= carried
        if frac == 1.0:
            del self.positions[sym]
        self.marks[sym] = mid
        t = {"symbol": sym, "first_ts": p.first_ts, "exit_ts": ts, "fraction": frac, "qty": qty,
             "avg_price": p.avg_price, "exit_price": px, "fees": fee + carried, "pnl": pnl,
             "ret": pnl / (qty * p.avg_price) if qty * p.avg_price else 0.0,
             "bars_held": (ts - p.first_ts) // self.tf_ms, "closed": frac == 1.0}
        self.trades.append(t)
        return t

    def _buy(self, row: dict, frac: float, equity: float) -> float:
        """Buy `frac` of `equity` (cut to the cash); returns the notional, 0 when nothing filled."""
        sym, ts = row["symbol"], row["candle_ts"]
        mid, hs, fee_rate = self._fill(row)
        notional = min(frac * equity, self.cash / (1 + fee_rate))
        if notional < self.min_order_usd:
            return 0.0
        px = mid * (1 + hs)
        fee = notional * fee_rate
        self.cash -= notional + fee
        self.traded_usd += notional
        self.fees_usd += fee
        p = self.positions.get(sym)
        if p is None:
            self.positions[sym] = Position(notional / px, px, fee, ts, px, px)
        else:
            qty = p.qty + notional / px
            p.avg_price = (p.qty * p.avg_price + notional) / qty
            p.qty, p.buy_fees = qty, p.buy_fees + fee
        self.marks[sym] = mid
        return notional

    def apply(self, ts: int, rows: list[dict]) -> list[dict]:
        """Execute hour `ts`'s answers (after `mark`); returns one action record per row."""
        out: dict[str, dict] = {}
        sells, buys = [], []
        for r in rows:
            q, pick, p, size = action(r)
            sym = r["symbol"]
            rec = {"symbol": sym, "bar_ts": ts, "question": q, "choice": pick, "p": p, "size": size,
                   "action": "none", "notional": 0.0}
            out[sym] = rec
            held = sym in self.positions
            if pick == "sell" and held:
                sells.append((r, size))
            elif (pick == "buy" and not held) or (pick == "add" and held):
                buys.append((r, size, p))
            elif pick in ("wait", "hold"):
                rec["action"] = pick
            # else: no answer, or an action that doesn't fit the position (sell or add
            # a coin not held, buy one held): nothing is done and the action stays "none".
        for r, size in sells:
            t = self._sell(r, size)
            out[r["symbol"]].update(action="sell", notional=t["qty"] * t["exit_price"])
        equity = self.equity()   # buy sizes are shares of the equity after this hour's sells
        for r, size, _ in sorted(buys, key=lambda b: (-b[2], b[0]["symbol"])):
            n = self._buy(r, size, equity)
            out[r["symbol"]].update(action=out[r["symbol"]]["choice"] if n else "no_cash", notional=n)
        self.last_ts = ts
        recs = list(out.values())
        self.actions.extend(recs)
        self.curve.append({"bar_ts": ts, "equity": self.equity(), "cash": self.cash,
                           "holdings": {s: p.qty for s, p in self.positions.items()}})
        return recs

    def step(self, ts: int, rows: list[dict]) -> list[dict]:
        self.mark(rows)
        return self.apply(ts, rows)


def run(rows: list[dict], venue: str, v3_cfg, tf_ms: int, until_ts: int | None = None) -> Account:
    """`venue`'s account after every logged hour of its rows before `until_ts` (all when None)."""
    acct = Account.new(venue, v3_cfg, tf_ms)
    for ts, hour in by_hour([r for r in rows if r.get("venue") == venue]).items():
        if until_ts is not None and ts >= until_ts:
            break
        acct.step(ts, hour)
    return acct


def last_spreads(rows: list[dict]) -> dict[tuple[str, str], float]:
    """(venue, symbol) -> the newest measured half-spread in the log, the fallback for a backfilled hour."""
    out: dict[tuple[str, str], tuple[int, float]] = defaultdict(lambda: (-1, 0.0))
    for r in rows:
        f = r.get("fill") or {}
        if f.get("source") == "quote" and r["candle_ts"] > out[(r["venue"], r["symbol"])][0]:
            out[(r["venue"], r["symbol"])] = (r["candle_ts"], float(f["half_spread_bps"]))
    return {k: v for k, (_, v) in out.items()}
