"""V3's pre-registered analysis on synthetic logs where the answer is known."""

import random
from datetime import datetime, timezone

import pytest

from jevtrade.v3 import evaluate as ev
from jevtrade.v3.settings import V3Config

H = 3_600_000
START = 1_800_000_000_000 - 1_800_000_000_000 % (24 * H)   # a UTC midnight
COINS = [f"C{i}/USD" for i in range(12)]
DAYS = 14


def cfg():
    return V3Config(symbols=COINS, start=datetime.fromtimestamp(START / 1000, tz=timezone.utc), weeks=2)


def closes(seed=0):
    """Random-walk hourly closes for every coin, through 8 days past the run (7-day returns exist)."""
    rng = random.Random(seed)
    px = {c: 100.0 for c in COINS}
    out = []
    for h in range(-48, DAYS * 24 + 8 * 24):
        ts = START + h * H
        for c in COINS:
            px[c] *= 1 + rng.gauss(0, 0.01)
            out.append({"symbol": c, "candle_ts": ts, "close": px[c]})
    return out


def decisions(close_rows, skill: bool, seed=1):
    """Entry asks for every coin and hour on both venues. With `skill`, Jev buys the coins that rise
    most over the next 24 hours; without, it buys at random."""
    px = ev.closes_frame(close_rows)
    rng = random.Random(seed)
    out = []
    for h in range(DAYS * 24):
        ts = START + h * H
        fwd = {c: ev.forward_return(px, c, ts, 24, H) for c in COINS}
        best = sorted(COINS, key=lambda c: fwd[c], reverse=True)[:1]
        for venue in ("coinbase", "binance"):
            for c in COINS:
                buy = (c in best) if skill else rng.random() < 1 / 12
                p_buy = 0.7 if buy else 0.2
                out.append({"venue": venue, "symbol": c, "candle_ts": ts, "close": px.at[ts, c],
                            "high": px.at[ts, c], "low": px.at[ts, c], "called_at": f"{ts}", "status": "answered",
                            "question": "entry",
                            "answers": {"entry": {"choice": "buy" if buy else "wait",
                                                  "probabilities": {"buy": p_buy, "wait": 1 - p_buy}},
                                        "entry_size": {"score": 0.0}},
                            "costs": {"round_trip_pct": 1.8 if venue == "coinbase" else 0.2},
                            "fill": {"price": None, "half_spread_bps": 2, "fee_bps": 90 if venue == "coinbase" else 10,
                                     "source": "quote"}})
    return out


@pytest.fixture(scope="module")
def data():
    c = closes()
    return c, decisions(c, skill=True), decisions(c, skill=False)


def test_primary_finds_real_skill(data):
    c, skilled, _ = data
    rep = ev.evaluate(skilled, c, cfg(), H, n_boot=500, n_random=3)
    pr = rep["primary"]
    assert pr["venue"] == "coinbase" and pr["hours"] == 24 and pr["days"] == DAYS
    assert pr["edge"] > 0.01 and pr["p_one_sided"] < 0.05 and pr["passed"] is True
    assert pr["ci95"][0] < pr["edge"] < pr["ci95"][1]


def test_primary_does_not_pass_on_random_buys(data):
    c, _, noise = data
    pr = ev.evaluate(noise, c, cfg(), H, n_boot=500, n_random=3)["primary"]
    assert pr["passed"] is False and pr["p_one_sided"] > 0.05


def test_timing_plus_selection_is_the_edge(data):
    c, skilled, _ = data
    px = ev.closes_frame(c)
    ts = ev.timing_selection(skilled, "coinbase", px, H)
    e = ev.edge(skilled, "coinbase", px, 24, H, n_boot=10)
    assert ts["timing"] + ts["selection"] == pytest.approx(e["edge"], abs=1e-12)
    assert ts["selection"] > 0 and ts["ic"] > 0          # it picks the best coin within each hour


def test_secondary_curve_and_baselines_are_reported(data):
    c, skilled, _ = data
    rep = ev.evaluate(skilled, c, cfg(), H, n_boot=50, n_random=3)
    for venue in ("coinbase", "binance"):
        v = rep["venues"][venue]
        assert [e["hours"] for e in v["edges"]] == list(ev.HORIZONS)
        assert all(e["edge"] is not None for e in v["edges"])
        b = v["baselines"]
        assert b["cash"]["return"] == 0 and b["equal_weight_hold"]["turnover"] == pytest.approx(0.995, abs=0.01)
        assert len(b["random"]["returns"]) == 3 and b["momentum"]["buys"] and b["reversal"]["buys"]
        assert v["edge_vs_all_24h"]["jev"] > 0
    # The same decisions cost more on Coinbase.
    assert rep["venues"]["coinbase"]["account"]["fees"] > rep["venues"]["binance"]["account"]["fees"]


def test_the_report_is_labelled_interim_until_the_run_is_over(data):
    c, skilled, _ = data
    rep = ev.evaluate(skilled, c, cfg(), H, n_boot=50, n_random=2)
    assert "INTERIM" in ev.markdown(rep, interim=True) and "Verdict" not in ev.markdown(rep, interim=True)
    assert "**Verdict: passed**" in ev.markdown(rep, interim=False)


def test_bootstrap_p_is_the_share_of_edges_at_or_below_zero():
    groups = {d: (1.0, 10, 0.0, 100) for d in range(20)}   # buys +10% vs asks 0% every day
    est, ci, p, days = ev.day_bootstrap(groups, n=200)
    assert est == pytest.approx(0.1) and p == 0.0 and days == 20
    assert ev.day_bootstrap({}, n=10) == (None, (None, None), None, 0)
