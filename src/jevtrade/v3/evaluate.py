"""V3's pre-registered analysis (docs/experiments.md, "V3"). Fixed before V3's first call.

    python -m jevtrade.v3.evaluate [--log data-log] [--interim]

Primary metric, the only one that decides the result: the **edge of Jev's buy
decisions** in the Coinbase account, the mean 24-hour return of the coins Jev
decided to buy (filled or not) minus the mean 24-hour return of every entry
ask, over the run [v3.start, v3.start + v3.weeks). Returns are close to close
on the Coinbase candles in `v3/closes`. It passes when the one-sided p-value
from a day-block bootstrap (`N_BOOT` resamples of whole UTC days, seed `SEED`)
is below `ALPHA`: p is the share of resampled edges at or below zero.

Everything else is reported, not used to decide: the edge at 1, 3, 6, 12 and
24 hours and 7 days for both venues; timing and selection; the within-hour IC
of P(buy); the Brier score of P(buy) against a 24-hour return above the round
trip; the edges of sell and add decisions and of buy size; each account's
result, fees and turnover; and the baselines (cash, equal-weight hold, BTC
hold, a daily momentum and a daily reversal rule, and random traders matched
to Jev's habits), all with the same venue's logged costs.

Before the run is over (24 hours after its last candle, so every primary
return exists) the report is printed only with `--interim`, labelled as not
the verdict.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from ..data.timeframes import timeframe_ms
from . import account as acc

PRIMARY_VENUE, PRIMARY_HOURS = "coinbase", 24
HORIZONS = (1, 3, 6, 12, 24, 168)        # hours
ALPHA, N_BOOT, SEED = 0.05, 10_000, 20261209
RULE_HOUR_UTC, RULE_TOP = 0, 10          # momentum / reversal: rebalance daily at 00:00 UTC, 10 coins
N_RANDOM = 100
DAY = 86_400_000


# ------------------------------------------------------------------ data

def read_jsonl(folder: Path) -> list[dict]:
    out = []
    for p in sorted(folder.glob("*.jsonl")):
        out += [json.loads(line) for line in p.read_text().splitlines() if line.strip()]
    return out


def closes_frame(closes: list[dict]) -> pd.DataFrame:
    """candle_ts x symbol -> close."""
    if not closes:
        return pd.DataFrame()
    df = pd.DataFrame(closes).drop_duplicates(["symbol", "candle_ts"], keep="last")
    return df.pivot(index="candle_ts", columns="symbol", values="close").sort_index()


def forward_return(px: pd.DataFrame, sym: str, ts: int, hours: int, tf_ms: int) -> float | None:
    try:
        a, b = px.at[ts, sym], px.at[ts + hours * tf_ms, sym]
    except KeyError:
        return None
    return None if pd.isna(a) or pd.isna(b) or a <= 0 else float(b / a - 1)


def final_rows(decisions: list[dict]) -> list[dict]:
    """One line per (venue, symbol, candle): the latest."""
    out = {}
    for r in sorted(decisions, key=lambda r: str(r.get("called_at") or "")):
        out[(r["venue"], r["symbol"], r["candle_ts"])] = r
    return list(out.values())


def _choice(r: dict) -> tuple[str | None, float | None]:
    if r.get("status") != "answered":
        return None, None
    a = (r.get("answers") or {}).get(r.get("question")) or {}
    probs = a.get("probabilities") or {}
    p = probs.get("buy") if r.get("question") == "entry" else None
    return a.get("choice"), (float(p) if p is not None else None)


# ------------------------------------------------------------------ edges

def day_bootstrap(groups: dict[int, tuple[float, float, float, float]], n: int = N_BOOT, seed: int = SEED):
    """Edge = (sum of buy returns / buys) - (sum of ask returns / asks), resampling whole days.

    `groups` maps a day to (buy return sum, buys, ask return sum, asks). Returns
    (edge, 95% interval, one-sided p that the edge is <= 0, days)."""
    days = sorted(groups)
    if not days:
        return None, (None, None), None, 0
    g = np.array([groups[d] for d in days], dtype=float)

    def stat(rows):
        b, a = rows[:, 1].sum(), rows[:, 3].sum()
        return rows[:, 0].sum() / b - rows[:, 2].sum() / a if b and a else math.nan

    est = stat(g)
    rng = np.random.default_rng(seed)
    draws = np.array([stat(g[rng.integers(0, len(days), len(days))]) for _ in range(n)])
    draws = draws[~np.isnan(draws)]
    if math.isnan(est) or not len(draws):
        return None, (None, None), None, len(days)
    lo, hi = np.percentile(draws, [2.5, 97.5])
    return float(est), (float(lo), float(hi)), float(np.mean(draws <= 0)), len(days)


def asks(rows: list[dict], venue: str) -> list[dict]:
    return [r for r in rows if r["venue"] == venue and r.get("question") == "entry" and _choice(r)[0] in ("buy", "wait")]


def edge(rows: list[dict], venue: str, px: pd.DataFrame, hours: int, tf_ms: int, n_boot: int = N_BOOT) -> dict:
    groups: dict[int, list[float]] = defaultdict(lambda: [0.0, 0, 0.0, 0])
    for r in asks(rows, venue):
        ret = forward_return(px, r["symbol"], r["candle_ts"], hours, tf_ms)
        if ret is None:
            continue
        g = groups[r["candle_ts"] // DAY]
        g[2] += ret
        g[3] += 1
        if _choice(r)[0] == "buy":
            g[0] += ret
            g[1] += 1
    est, ci, p, days = day_bootstrap({d: tuple(v) for d, v in groups.items()}, n_boot)
    return {"venue": venue, "hours": hours, "edge": est, "ci95": ci, "p_one_sided": p, "days": days,
            "buys": int(sum(v[1] for v in groups.values())), "asks": int(sum(v[3] for v in groups.values()))}


def timing_selection(rows: list[dict], venue: str, px: pd.DataFrame, tf_ms: int) -> dict:
    """Edge (24h) = timing (the hours Jev bought vs all asks) + selection (its coins vs that hour's asks)."""
    by_hour: dict[int, list[tuple[float, bool, float | None]]] = defaultdict(list)
    for r in asks(rows, venue):
        ret = forward_return(px, r["symbol"], r["candle_ts"], 24, tf_ms)
        if ret is not None:
            pick, p = _choice(r)
            by_hour[r["candle_ts"]].append((ret, pick == "buy", p))
    all_r = [x[0] for h in by_hour.values() for x in h]
    m = {ts: float(np.mean([x[0] for x in h])) for ts, h in by_hour.items()}
    buys = [(ts, x[0]) for ts, h in by_hour.items() for x in h if x[1]]
    if not buys or not all_r:
        return {"timing": None, "selection": None, "ic": None}
    timing = float(np.mean([m[ts] for ts, _ in buys]) - np.mean(all_r))
    selection = float(np.mean([r - m[ts] for ts, r in buys]))
    ics = []
    for ts, h in by_hour.items():
        ps = [(x[2], x[0] - m[ts]) for x in h if x[2] is not None]
        if len(ps) > 10:
            a = pd.Series([p for p, _ in ps]).rank()
            b = pd.Series([e for _, e in ps]).rank()
            if a.std() > 0 and b.std() > 0:
                ics.append(a.corr(b))
    return {"timing": timing, "selection": selection, "ic": float(np.mean(ics)) if ics else None,
            "ic_hours": len(ics)}


def brier(rows: list[dict], venue: str, px: pd.DataFrame, tf_ms: int) -> float | None:
    """P(buy) against 'the 24h return beat this venue's round trip for the coin'."""
    pairs = []
    for r in asks(rows, venue):
        ret = forward_return(px, r["symbol"], r["candle_ts"], 24, tf_ms)
        p = _choice(r)[1]
        if ret is not None and p is not None:
            pairs.append((p, float(ret > (r.get("costs") or {}).get("round_trip_pct", 0) / 100)))
    return float(np.mean([(p - y) ** 2 for p, y in pairs])) if pairs else None


def manage_edges(rows: list[dict], venue: str, px: pd.DataFrame, tf_ms: int) -> dict:
    """24h return after holds minus after sells (sells avoided worse), and after adds minus after holds."""
    r_by: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        if r["venue"] != venue or r.get("question") != "manage":
            continue
        pick = _choice(r)[0]
        ret = forward_return(px, r["symbol"], r["candle_ts"], 24, tf_ms)
        if pick and ret is not None:
            r_by[pick].append(ret)
    mean = lambda k: float(np.mean(r_by[k])) if r_by[k] else None  # noqa: E731
    hold, sell, add = mean("hold"), mean("sell"), mean("add")
    return {"sell_edge": None if hold is None or sell is None else hold - sell,
            "add_edge": None if hold is None or add is None else add - hold,
            "n": {k: len(v) for k, v in r_by.items()}}


def size_edge(rows: list[dict], venue: str, px: pd.DataFrame, tf_ms: int) -> float | None:
    """Rank correlation of the chosen buy size with the 24h return, over Jev's buys."""
    pairs = []
    for r in asks(rows, venue):
        if _choice(r)[0] != "buy":
            continue
        ret = forward_return(px, r["symbol"], r["candle_ts"], 24, tf_ms)
        score = ((r.get("answers") or {}).get("entry_size") or {}).get("score")
        if ret is not None and score is not None:
            pairs.append((score, ret))
    if len(pairs) < 10:
        return None
    a, b = pd.Series([s for s, _ in pairs]).rank(), pd.Series([x for _, x in pairs]).rank()
    return float(a.corr(b)) if a.std() > 0 and b.std() > 0 else None


# ------------------------------------------------------------------ baselines

class Book:
    """A plain account for the baselines: fills at the close, crossing the venue's half-spread and fee."""

    def __init__(self, cash: float):
        self.cash, self.qty, self.fees, self.traded = cash, {}, 0.0, 0.0

    def equity(self, prices: dict[str, float]) -> float:
        return self.cash + sum(q * prices.get(s, 0.0) for s, q in self.qty.items())

    def buy(self, sym: str, usd: float, px: float, hs: float, fee: float) -> None:
        usd = min(usd, self.cash / (1 + fee))
        if usd < 1 or not px:
            return
        self.cash -= usd * (1 + fee)
        self.qty[sym] = self.qty.get(sym, 0.0) + usd / (px * (1 + hs))
        self.fees += usd * fee
        self.traded += usd

    def sell(self, sym: str, px: float, hs: float, fee: float) -> None:
        q = self.qty.pop(sym, 0.0)
        if q and px:
            proceeds = q * px * (1 - hs)
            self.cash += proceeds * (1 - fee)
            self.fees += proceeds * fee
            self.traded += proceeds


def venue_costs(rows: list[dict], venue: str, v3_cfg) -> tuple[float, dict[str, float]]:
    """(fee, {symbol: median half-spread}) as fractions, from the log; the default when unseen."""
    hs: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        if r["venue"] == venue and (r.get("fill") or {}).get("source") == "quote":
            hs[r["symbol"]].append(float(r["fill"]["half_spread_bps"]))
    return v3_cfg.venues[venue].fee_bps / 10_000, {s: float(np.median(v)) / 10_000 for s, v in hs.items()}


def simulate(px: pd.DataFrame, hours: list[int], decide, v3_cfg, fee: float, spreads: dict[str, float],
             default_hs: float) -> dict:
    """Run `decide(book, ts, prices) -> [("sell", sym) | ("buy", sym, share_of_equity)]` over `hours`."""
    book, curve = Book(v3_cfg.initial_equity), []
    buys = []
    for ts in hours:
        prices = {s: float(v) for s, v in px.loc[ts].items() if pd.notna(v)} if ts in px.index else {}
        if not prices:
            continue
        orders = decide(book, ts, prices)
        for o in [o for o in orders if o[0] == "sell"]:
            book.sell(o[1], prices.get(o[1], 0.0), spreads.get(o[1], default_hs), fee)
        eq = book.equity(prices)
        for o in [o for o in orders if o[0] == "buy"]:
            if o[1] in prices:
                book.buy(o[1], o[2] * eq, prices[o[1]], spreads.get(o[1], default_hs), fee)
                buys.append((o[1], ts))
        curve.append(book.equity(prices))
    end = curve[-1] if curve else v3_cfg.initial_equity
    peak, dd = v3_cfg.initial_equity, 0.0
    for e in curve:
        peak = max(peak, e)
        dd = min(dd, e / peak - 1)
    return {"return": end / v3_cfg.initial_equity - 1, "drawdown": dd, "fees": book.fees,
            "turnover": book.traded / v3_cfg.initial_equity, "buys": buys, "curve": curve}


def rule(px: pd.DataFrame, tf_ms: int, top: bool):
    """Daily at 00:00 UTC hold the RULE_TOP coins with the highest (top) or lowest past-24h return."""
    def decide(book, ts, prices):
        if (ts // tf_ms) % 24 != RULE_HOUR_UTC:
            return []
        past = {s: forward_return(px, s, ts - 24 * tf_ms, 24, tf_ms) for s in prices}
        ranked = sorted((s for s, r in past.items() if r is not None), key=lambda s: past[s], reverse=top)
        want = set(ranked[:RULE_TOP])
        return ([("sell", s) for s in list(book.qty) if s not in want]
                + [("buy", s, 1 / RULE_TOP) for s in sorted(want - set(book.qty))])
    return decide


def jev_habits(rows: list[dict], venue: str, v3_cfg, tf_ms: int) -> dict:
    """Jev's buy rate per entry ask, the equity shares of its filled buys, and how long it held a coin."""
    a = acc.run(rows, venue, v3_cfg, tf_ms)
    entries = asks(rows, venue)
    rate = sum(_choice(r)[0] == "buy" for r in entries) / len(entries) if entries else 0.0
    shares = [x["size"] for x in a.actions if x["action"] == "buy"] or [0.1]
    holds = [t["bars_held"] for t in a.trades if t["closed"]] or [24]
    return {"rate": rate, "shares": shares, "holds": holds}


def random_trader(seed: int, habits: dict, tf_ms: int):
    rng, until = random.Random(seed), {}

    def decide(book, ts, prices):
        orders = [("sell", s) for s in list(book.qty) if until.get(s, 0) <= ts]
        for s in sorted(prices):
            if s not in book.qty and rng.random() < habits["rate"]:
                until[s] = ts + rng.choice(habits["holds"]) * tf_ms
                orders.append(("buy", s, rng.choice(habits["shares"])))
        return orders
    return decide


def baselines(rows: list[dict], venue: str, px: pd.DataFrame, hours: list[int], v3_cfg, tf_ms: int,
              n_random: int = N_RANDOM) -> dict:
    fee, spreads = venue_costs(rows, venue, v3_cfg)
    hs0 = v3_cfg.venues[venue].default_half_spread_bps / 10_000
    run = lambda d: simulate(px, hours, d, v3_cfg, fee, spreads, hs0)  # noqa: E731
    first = hours[0] if hours else None
    # The equal-weight hold buys every V3 coin with a close in the first hour.
    coins = ([s for s in v3_cfg.symbols if s in px.columns and pd.notna(px.at[first, s])]
             if first is not None and first in px.index else [])
    hold = lambda syms: (lambda book, ts, prices: [("buy", s, 0.995 / len(syms)) for s in syms] if ts == first else [])  # noqa: E731
    out = {"cash": {"return": 0.0, "drawdown": 0.0, "fees": 0.0, "turnover": 0.0, "buys": []},
           "equal_weight_hold": run(hold(coins)) if coins else None,
           "btc_hold": run(hold(["BTC/USD"])) if "BTC/USD" in coins else None,
           "momentum": run(rule(px, tf_ms, top=True)),
           "reversal": run(rule(px, tf_ms, top=False))}
    habits = jev_habits(rows, venue, v3_cfg, tf_ms)
    rand = [run(random_trader(s, habits, tf_ms))["return"] for s in range(n_random)] if n_random else []
    out["random"] = {"median_return": float(np.median(rand)) if rand else None,
                     "p05": float(np.percentile(rand, 5)) if rand else None,
                     "p95": float(np.percentile(rand, 95)) if rand else None, "habits": {
                         "buy_rate": habits["rate"], "median_share": float(np.median(habits["shares"])),
                         "median_hold_hours": float(np.median(habits["holds"]))}, "returns": rand}
    return out


def edge_vs_all(buys: list[tuple[str, int]], px: pd.DataFrame, hours: int, tf_ms: int, span: list[int]) -> float | None:
    """Mean `hours` return of a strategy's buys minus that of every coin-hour in `span`: comparable
    across Jev and the baselines, whose buys aren't entry asks."""
    rb = [forward_return(px, s, ts, hours, tf_ms) for s, ts in buys]
    rb = [x for x in rb if x is not None]
    ra = [forward_return(px, s, ts, hours, tf_ms) for ts in span if ts in px.index for s in px.columns]
    ra = [x for x in ra if x is not None]
    return float(np.mean(rb) - np.mean(ra)) if rb and ra else None


# ------------------------------------------------------------------ report

def evaluate(decisions: list[dict], closes: list[dict], v3_cfg, tf_ms: int = 3_600_000,
             n_boot: int = N_BOOT, n_random: int = N_RANDOM) -> dict:
    start, end = v3_cfg.start_ms(), v3_cfg.end_ms()
    rows = [r for r in final_rows(decisions) if start <= r["candle_ts"] < end]
    px = closes_frame(closes)
    hours = sorted({r["candle_ts"] for r in rows})
    out = {"run": {"start": start, "end": end, "hours_logged": len(hours), "decisions": len(rows)},
           "primary": edge(rows, PRIMARY_VENUE, px, PRIMARY_HOURS, tf_ms, n_boot)}
    p = out["primary"]["p_one_sided"]
    out["primary"]["passed"] = None if p is None else bool(p < ALPHA and out["primary"]["edge"] > 0)
    out["venues"] = {}
    for venue in v3_cfg.venues:
        a = acc.run(rows, venue, v3_cfg, tf_ms)
        base = baselines(rows, venue, px, hours, v3_cfg, tf_ms, n_random)
        ew = (base["equal_weight_hold"] or {}).get("return")
        jev_buys = [(r["symbol"], r["candle_ts"]) for r in asks(rows, venue) if _choice(r)[0] == "buy"]
        peak, dd = v3_cfg.initial_equity, 0.0
        for pt in a.curve:
            peak = max(peak, pt["equity"])
            dd = min(dd, pt["equity"] / peak - 1)
        ret = a.equity() / v3_cfg.initial_equity - 1
        out["venues"][venue] = {
            "edges": [edge(rows, venue, px, h, tf_ms, n_boot) for h in HORIZONS],
            "timing_selection": timing_selection(rows, venue, px, tf_ms),
            "brier": brier(rows, venue, px, tf_ms),
            "manage": manage_edges(rows, venue, px, tf_ms),
            "size_edge": size_edge(rows, venue, px, tf_ms),
            "account": {"return": ret, "excess_vs_equal_weight": None if ew is None else ret - ew,
                        "drawdown": dd, "fees": a.fees_usd, "turnover": a.traded_usd / v3_cfg.initial_equity,
                        "buys": sum(x["action"] in ("buy", "add") for x in a.actions),
                        "sells": sum(x["action"] == "sell" for x in a.actions)},
            "baselines": base,
            "edge_vs_all_24h": {"jev": edge_vs_all(jev_buys, px, 24, tf_ms, hours),
                                "momentum": edge_vs_all(base["momentum"]["buys"], px, 24, tf_ms, hours),
                                "reversal": edge_vs_all(base["reversal"]["buys"], px, 24, tf_ms, hours)},
        }
    return out


def _f(x, pct=True, d=2):
    if x is None:
        return "–"
    return f"{x * 100:+.{d}f}%" if pct else f"{x:.{d}f}"


def markdown(rep: dict, interim: bool) -> str:
    pr = rep["primary"]
    lines = ["# V3 results" + (" — INTERIM, not the verdict" if interim else ""), ""]
    when = lambda ms: datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")  # noqa: E731
    lines += [f"Run {when(rep['run']['start'])} to {when(rep['run']['end'])}: {rep['run']['hours_logged']} hours, "
              f"{rep['run']['decisions']:,} decisions.", "",
              "## Primary: edge of Jev's buy decisions (Coinbase, 24 hours)", "",
              f"**{_f(pr['edge'])}** (95% CI {_f(pr['ci95'][0])} to {_f(pr['ci95'][1])}), one-sided p = "
              f"{_f(pr['p_one_sided'], pct=False, d=4)}, {pr['buys']:,} buys of {pr['asks']:,} entry asks over "
              f"{pr['days']} days.", ""]
    if not interim:
        lines += [f"**Verdict: {'passed' if pr['passed'] else 'not passed'}** (pre-registered: edge > 0, "
                  f"p < {ALPHA}).", ""]
    for venue, v in rep["venues"].items():
        a, b = v["account"], v["baselines"]
        lines += [f"## {venue.capitalize()} (reported, not the verdict)", "",
                  "| Horizon | " + " | ".join(f"{e['hours']}h" for e in v["edges"]) + " |",
                  "| :- |" + " -: |" * len(v["edges"]),
                  "| Buy edge | " + " | ".join(_f(e["edge"]) for e in v["edges"]) + " |", "",
                  f"Timing {_f(v['timing_selection']['timing'])}, selection {_f(v['timing_selection']['selection'])}, "
                  f"within-hour IC {_f(v['timing_selection']['ic'], pct=False, d=3)}; Brier {_f(v['brier'], pct=False, d=4)}; "
                  f"sell edge {_f(v['manage']['sell_edge'])}, add edge {_f(v['manage']['add_edge'])}, "
                  f"size rank correlation {_f(v['size_edge'], pct=False, d=3)}.", "",
                  "| Account | Return | Max drawdown | Fees | Turnover |", "| :- | -: | -: | -: | -: |",
                  f"| Jev | {_f(a['return'])} | {_f(a['drawdown'])} | ${a['fees']:,.0f} | {a['turnover']:.1f}x |"]
        for name in ("equal_weight_hold", "btc_hold", "momentum", "reversal", "cash"):
            x = b.get(name)
            if x:
                lines.append(f"| {name.replace('_', ' ')} | {_f(x['return'])} | {_f(x['drawdown'])} | "
                             f"${x['fees']:,.0f} | {x['turnover']:.1f}x |")
        r = b["random"]
        lines += [f"| random traders (median of {len(r['returns'])}) | {_f(r['median_return'])} | | | |", "",
                  f"Jev's excess return over the equal-weight hold: {_f(a['excess_vs_equal_weight'])}; "
                  f"{a['buys']} buys and adds, {a['sells']} sells.", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    from ..config import load_config

    ap = argparse.ArgumentParser(description="V3's pre-registered analysis")
    ap.add_argument("--log", default=None, help="a data-log checkout (default: forward_log.local_dir)")
    ap.add_argument("--interim", action="store_true", help="report before the run is over (not the verdict)")
    ap.add_argument("--json", action="store_true", help="print the full report as JSON")
    args = ap.parse_args(argv)
    cfg = load_config()
    if cfg.v3.start is None:
        raise SystemExit("v3.start is not set: V3 has not started")
    tf_ms = timeframe_ms(cfg.data.timeframe)
    over = time.time() * 1000 >= cfg.v3.end_ms() + PRIMARY_HOURS * tf_ms
    if not over and not args.interim:
        raise SystemExit("the run isn't over (24 hours after its last candle); pass --interim for a report "
                         "that is not the verdict")
    root = Path(args.log or cfg.forward_log.local_dir) / "v3"
    rep = evaluate(read_jsonl(root / "decisions"), read_jsonl(root / "closes"), cfg.v3, tf_ms)
    print(json.dumps(rep, default=str, indent=1) if args.json else markdown(rep, interim=not over))


if __name__ == "__main__":
    main()
