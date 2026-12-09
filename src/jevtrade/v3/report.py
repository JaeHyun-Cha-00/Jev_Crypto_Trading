"""The README's results table while V3 runs: both venue accounts beside two passive holds.

Monitoring only: it shows the accounts, not the primary metric, which is
computed once when the run is over (jevtrade.v3.evaluate). `python -m
jevtrade.forward.report` builds this table when config.experiment is v3.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone

from ..forward.report import END, START, _pct
from . import account as acc
from . import evaluate as ev


def _change(curve: list[float], hours_back: int | None, initial: float) -> float | None:
    if not curve:
        return None
    if hours_back is None:
        return curve[-1] / initial - 1
    return None if len(curve) <= hours_back else curve[-1] / curve[-1 - hours_back] - 1


def _drawdown(curve: list[float], initial: float) -> float:
    peak, worst = initial, 0.0
    for e in curve:
        peak = max(peak, e)
        worst = min(worst, e / peak - 1)
    return worst


def table(decisions: list[dict], closes: list[dict], app_cfg, now: float | None = None) -> str:
    v3, tf_ms = app_cfg.v3, 3_600_000
    stamp = datetime.fromtimestamp(time.time() if now is None else now, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    when = lambda ms: datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")  # noqa: E731
    start = v3.start_ms()
    rows = [r for r in ev.final_rows(decisions) if r["candle_ts"] >= start]
    hours = sorted({r["candle_ts"] for r in rows})
    if not hours:
        return f"{START}\nV3 starts at {when(start)}; no hour logged yet (checked {stamp}).\n{END}"
    initial = v3.initial_equity
    px = ev.closes_frame(closes)
    jev = {v: acc.run(rows, v, v3, tf_ms) for v in ("coinbase", "binance")}
    curves = {f"Jev · {v.capitalize()}": [p["equity"] for p in a.curve] for v, a in jev.items()}
    fee, spreads = ev.venue_costs(rows, "coinbase", v3)
    hs0 = v3.venues["coinbase"].default_half_spread_bps / 10_000
    first = hours[0]
    coins = [s for s in v3.symbols if first in px.index and s in px.columns and px.at[first, s] == px.at[first, s]]
    for name, syms in ((f"Equal-weight hold ({len(coins)} coins)", coins), ("BTC hold", ["BTC/USD"])):
        if syms and set(syms) <= set(coins):
            sim = ev.simulate(px, hours, lambda b, ts, p, syms=syms: [("buy", s, 0.995 / len(syms)) for s in syms]
                              if ts == first else [], v3, fee, spreads, hs0)
            curves[name] = sim["curve"]
    lines = ["| | " + " | ".join(curves) + " |", "| :- |" + " -: |" * len(curves),
             "| Balance | " + " | ".join(f"${c[-1]:,.0f}" if c else "–" for c in curves.values()) + " |",
             "| Last 24 hours | " + " | ".join(_pct(_change(c, 24, initial)) for c in curves.values()) + " |",
             "| Last 7 days | " + " | ".join(_pct(_change(c, 24 * 7, initial)) for c in curves.values()) + " |",
             "| Since start | " + " | ".join(_pct(_change(c, None, initial)) for c in curves.values()) + " |",
             "| Worst drawdown | " + " | ".join(_pct(_drawdown(c, initial)) for c in curves.values()) + " |"]
    detail = " ".join(
        f"{v.capitalize()}: {len(a.positions)} coins held, ${a.cash:,.0f} cash, "
        f"{sum(x['action'] in ('buy', 'add') for x in a.actions)} buys and adds, "
        f"{sum(x['action'] == 'sell' for x in a.actions)} sells, ${a.fees_usd:,.0f} in fees."
        for v, a in jev.items())
    note = (f"V3 (docs/experiments.md): simulated with fake money from ${initial:,.0f} per account since "
            f"{when(start)}, through the hour ending {when(hours[-1] + tf_ms)}. The holds pay Coinbase's costs. "
            f"Monitoring only: the verdict is computed once, after {when(v3.end_ms() + 24 * tf_ms)}. "
            f"Updated daily (last run {stamp}).")
    return "\n".join([START, *lines, "", detail, "", f"<sub>{note}</sub>", END])
