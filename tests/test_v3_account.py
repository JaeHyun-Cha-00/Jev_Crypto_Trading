"""V3's venue account: Score sizes, partial sells, adds, venue costs, order of execution."""

import pytest

from jevtrade.v3 import account as acc
from jevtrade.v3.settings import V3Config

H = 3_600_000
T = 1_800_000_000_000 - 1_800_000_000_000 % H
CFG = V3Config()
# Score positions: BUY_LEVELS index 3 = 10%, index 5 = 20%; SELL_LEVELS index 4 = 50%, 9 = 100%.


def row(sym, ts, q, pick, p=0.7, close=100.0, size=None, venue="coinbase", fee_bps=0, hs_bps=0, price=None):
    answers = {q: {"choice": pick, "probabilities": {pick: p}}}
    size_q = {"buy": "entry_size", "add": "add_size", "sell": "sell_size"}.get(pick)
    if size_q:
        answers[size_q] = {"score": size}
    return {"venue": venue, "symbol": sym, "candle_ts": ts, "close": close, "high": close, "low": close,
            "status": "answered", "question": q, "called_at": f"t{ts}", "answers": answers,
            "fill": {"price": price, "half_spread_bps": hs_bps, "fee_bps": fee_bps,
                     "source": "quote" if price else "close"}}


def new():
    return acc.Account.new("coinbase", CFG, H)


def test_buy_size_comes_from_the_score():
    a = new()
    a.step(T, [row("A", T, "entry", "buy", size=3.0)])            # 10% of equity
    assert a.positions["A"].qty == pytest.approx(10.0) and a.cash == pytest.approx(9_000)
    a.step(T + H, [row("B", T + H, "entry", "buy", size=2.5)])    # halfway between 5% and 10%
    assert a.positions["B"].qty * 100 == pytest.approx(0.075 * 10_000)


def test_costs_fee_and_half_spread_on_both_sides():
    a = new()
    a.step(T, [row("A", T, "entry", "buy", size=3.0, fee_bps=90, hs_bps=10, price=100.0)])
    p = a.positions["A"]
    assert p.avg_price == pytest.approx(100.1) and a.cash == pytest.approx(10_000 - 1_000 - 9.0)
    a.step(T + H, [row("A", T + H, "manage", "sell", size=9.0, fee_bps=90, hs_bps=10, price=100.0)])
    t = a.trades[0]
    assert t["closed"] and "A" not in a.positions
    proceeds = 1_000 / 100.1 * 99.9
    assert t["pnl"] == pytest.approx(proceeds - 1_000 - proceeds * 0.009 - 9.0)
    assert a.cash == pytest.approx(10_000 + t["pnl"])


def test_partial_sell_keeps_the_rest_at_the_same_average():
    a = new()
    a.step(T, [row("A", T, "entry", "buy", size=5.0, fee_bps=100)])          # 20%: $2,000, fee $20
    a.step(T + H, [row("A", T + H, "manage", "sell", size=4.0, close=110.0, fee_bps=100)])   # sell half
    p, t = a.positions["A"], a.trades[0]
    assert not t["closed"] and t["fraction"] == pytest.approx(0.5)
    assert p.qty == pytest.approx(10.0) and p.avg_price == 100.0 and p.buy_fees == pytest.approx(10.0)
    assert t["pnl"] == pytest.approx(10 * 10 - 11.0 - 10.0)   # gain, minus the sell fee and half the buy fee


def test_add_moves_the_average_price():
    a = new()
    a.step(T, [row("A", T, "entry", "buy", size=3.0)])                       # $1,000 at 100
    a.step(T + H, [row("A", T + H, "manage", "add", size=3.0, close=200.0)])  # 10% of $11,000 at 200
    p = a.positions["A"]
    assert p.qty == pytest.approx(10 + 1_100 / 200)
    assert p.avg_price == pytest.approx(2_100 / p.qty) and p.first_ts == T
    v = a.view("A", T + 2 * H).position
    assert v["hours_held"] == 2 and v["return_since_buy_pct"] == pytest.approx(round((200 / p.avg_price - 1) * 100, 2))


def test_sells_fill_first_then_buys_most_probable_first_cut_to_cash():
    a = new()
    a.step(T, [row("A", T, "entry", "buy", size=9.0)])                       # all of it in A
    assert a.cash == pytest.approx(0)
    a.step(T + H, [row("A", T + H, "manage", "sell", size=4.0),               # frees $5,000
                   row("B", T + H, "entry", "buy", p=0.6, size=8.0),          # 75%, but less likely
                   row("C", T + H, "entry", "buy", p=0.9, size=7.0)])         # 50% of $10,000, goes first
    assert a.positions["C"].qty * 100 == pytest.approx(5_000)
    assert "B" not in a.positions
    assert {r["symbol"]: r["action"] for r in a.actions[-3:]} == {"A": "sell", "C": "buy", "B": "no_cash"}


def test_nothing_happens_without_an_answer_or_a_size():
    a = new()
    err = dict(row("A", T, "entry", "buy", size=3.0), status="error")
    no_size = row("B", T, "entry", "buy")
    no_size["answers"].pop("entry_size")
    wrong = row("C", T, "manage", "sell", size=9.0)   # sells a coin the account doesn't hold
    a.step(T, [err, no_size, wrong, row("D", T, "entry", "wait")])
    assert a.positions == {} and a.cash == 10_000
    assert {r["symbol"]: r["action"] for r in a.actions} == {"A": "none", "B": "none", "C": "none", "D": "wait"}


def test_run_replays_one_venue_only():
    rows = [row("A", T, "entry", "buy", size=3.0, venue="coinbase"),
            row("A", T, "entry", "buy", size=5.0, venue="binance")]
    assert acc.run(rows, "coinbase", CFG, H).positions["A"].qty == pytest.approx(10.0)
    assert acc.run(rows, "binance", CFG, H).positions["A"].qty == pytest.approx(20.0)


def test_last_spreads_keeps_the_newest_quote():
    rows = [row("A", T, "entry", "wait", hs_bps=3, price=100.0), row("A", T + H, "entry", "wait", hs_bps=7, price=100.0),
            row("A", T + 2 * H, "entry", "wait", hs_bps=99)]   # a close fill, not a measured quote
    assert acc.last_spreads(rows) == {("coinbase", "A"): 7.0}
