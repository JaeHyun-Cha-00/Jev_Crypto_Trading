"""The results table in README.md, rebuilt once a day from the forward log.

`python -m jevtrade.forward.report [--log <data-log dir>] [--readme README.md]`
replays Jev's paper account and two passive baselines through the same
simulated account (same hours, prices, fees and spreads) and rewrites the part
of the README between the two markers below. The `readme` workflow runs it
daily and commits the README when the table changed.
"""

from __future__ import annotations

import argparse
import re
import time
from datetime import datetime, timezone
from pathlib import Path

from ..data.timeframes import timeframe_ms
from .agent import Account, by_hour, run
from .log import load_rows

START, END = "<!-- jev-stats:start -->", "<!-- jev-stats:end -->"
# Coinbase Advanced's US entry-tier taker fee since 2026-09-16. V2 runs with
# jev_paper.fee_bps 60 (the earlier rate) and its prompt quotes costs from it, so
# the account keeps that; the table also shows what today's fee would have cost.
CURRENT_TAKER_BPS = 90
_BLOCK = re.compile(re.escape(START) + r".*?" + re.escape(END), re.S)


def buy_and_hold(hours: dict[int, list[dict]], symbols: set[str], paper, tf_ms: int) -> Account:
    """Equal shares of `symbols` bought at the first hour's prices (with the same costs), never sold."""
    a = Account.new(paper, tf_ms)
    for i, (ts, hour) in enumerate(hours.items()):
        a.mark(hour)
        if i == 0:
            buy = [r for r in hour if r["symbol"] in symbols]
            eq = a.equity()
            for r in buy:
                a._buy(r, 0.995 / len(buy), eq, "buy & hold")
        a.apply(ts, [])   # records the hour on the curve
    return a


def change(a: Account, hours_back: int | None, initial: float) -> float | None:
    """The equity change over the last `hours_back` hours (None: since the start)."""
    curve = a.curve
    if not curve:
        return None
    now = curve[-1]["equity"]
    if hours_back is None:
        return now / initial - 1
    if len(curve) <= hours_back:
        return None
    return now / curve[-1 - hours_back]["equity"] - 1


def drawdown(a: Account, initial: float) -> float:
    peak, worst = initial, 0.0
    for p in a.curve:
        peak = max(peak, p["equity"])
        worst = min(worst, p["equity"] / peak - 1)
    return worst


def _pct(v: float | None) -> str:
    return "–" if v is None else f"{v:+.1%}".replace("-", "−")


def table(rows: list[dict], app_cfg, now: float | None = None) -> str:
    """The markdown block (markers included) for the forward log `rows`."""
    paper, tf_ms = app_cfg.jev_paper, timeframe_ms(app_cfg.data.timeframe)
    initial = paper.initial_equity
    hours = by_hour(rows)
    stamp = datetime.fromtimestamp(time.time() if now is None else now, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    if not hours:
        return f"{START}\n_No hours tracked yet (checked {stamp})._\n{END}"

    jev = run(rows, paper, tf_ms)
    first = hours[min(hours)]
    accounts = {
        "Jev": jev,
        "BTC buy & hold": buy_and_hold(hours, {"BTC/USD"}, paper, tf_ms),
        f"Equal-weight buy & hold ({len(first)} coins)": buy_and_hold(hours, {r["symbol"] for r in first},
                                                                     paper, tf_ms),
    }
    start = app_cfg.forward_log.start_ms() or min(hours)
    since = datetime.fromtimestamp(start / 1000, timezone.utc).strftime("%Y-%m-%d")
    last = datetime.fromtimestamp((max(hours) + tf_ms) / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        "| | " + " | ".join(accounts) + " |",
        "| :- |" + " -: |" * len(accounts),
        "| Balance | " + " | ".join(f"${a.equity():,.0f}" for a in accounts.values()) + " |",
        "| Last 24 hours | " + " | ".join(_pct(change(a, 24, initial)) for a in accounts.values()) + " |",
        "| Last 7 days | " + " | ".join(_pct(change(a, 24 * 7, initial)) for a in accounts.values()) + " |",
        f"| Since {since} | " + " | ".join(_pct(change(a, None, initial)) for a in accounts.values()) + " |",
        "| Worst drawdown | " + " | ".join(_pct(drawdown(a, initial)) for a in accounts.values()) + " |",
    ]
    won = sum(t["pnl"] > 0 for t in jev.trades)
    fees = sum(t["fees"] for t in jev.trades)
    detail = (f"Jev holds {len(jev.holdings)} coins and ${jev.cash:,.0f} in cash; it has closed "
              f"{len(jev.trades)} trades ({won / len(jev.trades):.0%} at a profit) and paid ${fees:,.0f} in "
              "taker fees, with spreads on top." if jev.trades else
              f"Jev holds {len(jev.holdings)} coins and ${jev.cash:,.0f} in cash; no trade has closed yet.")
    if paper.fee_bps != CURRENT_TAKER_BPS:
        now_fee = paper.model_copy(update={"fee_bps": CURRENT_TAKER_BPS})
        jev_now = run(rows, now_fee, tf_ms)
        ew_now = buy_and_hold(hours, {r["symbol"] for r in first}, now_fee, tf_ms)
        detail += (f" These fills pay a {paper.fee_bps / 100:.2f}% taker fee, Coinbase Advanced's rate before "
                   f"2026-09-16; at today's {CURRENT_TAKER_BPS / 100:.2f}% Jev's account would be "
                   f"${jev_now.equity():,.0f} ({_pct(change(jev_now, None, initial))}) and the equal-weight "
                   f"hold {_pct(change(ew_now, None, initial))}.")
    note = (f"Simulated with fake money from ${initial:,.0f} each, through the hour ending {last}; "
            f"updated daily (last run {stamp}).")
    return "\n".join([START, *lines, "", detail, "", f"<sub>{note}</sub>", END])


def update(readme: Path, block: str) -> bool:
    """Replace the README's marked block with `block`; True when the file changed."""
    text = readme.read_text()
    if not _BLOCK.search(text):
        raise SystemExit(f"{readme} has no {START} ... {END} block to fill")
    new = _BLOCK.sub(lambda _: block, text, count=1)
    if new == text:
        return False
    readme.write_text(new)
    return True


def main(argv: list[str] | None = None) -> None:
    from ..config import load_config

    p = argparse.ArgumentParser(description="Rewrite the README's results table from a data-log checkout.")
    p.add_argument("--log", help="a data-log checkout (default: forward_log.local_dir)")
    p.add_argument("--readme", default="README.md")
    p.add_argument("--config", help="config YAML (default: config/default.yaml)")
    args = p.parse_args(argv)
    cfg = load_config(args.config)
    log_dir = Path(args.log or cfg.forward_log.local_dir)
    if cfg.experiment == "v3":   # both venue accounts (jevtrade.v3.report)
        from ..v3 import evaluate as ev
        from ..v3.report import table as v3_table

        decisions = ev.read_jsonl(log_dir / "v3" / "decisions")
        block, n = v3_table(decisions, ev.read_jsonl(log_dir / "v3" / "closes"), cfg), len(decisions)
    else:
        rows = load_rows(log_dir, cfg.forward_log.start_ms(), round_trip=2 * cfg.jev_paper.typical_side_cost())
        block, n = table(rows, cfg), len(rows)
    changed = update(Path(args.readme), block)
    print(f"{args.readme}: {'updated' if changed else 'unchanged'} ({n:,} decisions)")


if __name__ == "__main__":
    main()
