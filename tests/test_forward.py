"""Reading the forward log back: parse, join, score and load from a data-log checkout."""

from pathlib import Path

import pytest

from jevtrade.forward.log import join, load_rows, parse_jsonl, right

FIXTURE = Path(__file__).parent / "fixtures" / "forward"
T0 = 1791086400000   # the first fixture candle, 2026-10-04T04:00Z
H = 3_600_000


def load(folder):
    return [r for p in sorted((FIXTURE / folder).glob("*.jsonl")) for r in parse_jsonl(p.read_text())]


@pytest.fixture
def rows():
    return join(load("decisions"), load("outcomes"), round_trip=0.015)


def by(rows, sym, i):
    return next(r for r in rows if r["symbol"] == sym and r["candle_ts"] == T0 + i * H)


def test_parse_drops_large_fields_and_bad_lines():
    recs = load("decisions")
    assert len(recs) == 8   # the "not json" line is skipped
    assert all("state" not in r and "raw_response" not in r and "input_hash" not in r for r in recs)


def test_join_one_row_per_candle_newest_first(rows):
    assert len(rows) == 7
    assert [r["candle_ts"] for r in rows] == sorted((r["candle_ts"] for r in rows), reverse=True)
    # The later line for a candle wins; an error with nothing after it stays an error.
    assert by(rows, "ETH/USD", 1)["status"] == "answered"
    assert by(rows, "ETH/USD", 2)["status"] == "error"


def test_join_scores_each_choice(rows):
    buy = by(rows, "BTC/USD", 0)   # bought, and the price rose 3%: more than a round trip
    assert buy["question"] == "entry" and buy["choice"] == "buy_normal" and buy["right"] is True
    assert buy["p_choice"] == 0.6 and buy["p_buy"] == pytest.approx(0.6 + 2 * 0.1333, abs=1e-3) and buy["p_sell"] is None
    sell = by(rows, "BTC/USD", 1)  # sold, and the price then rose
    assert sell["choice"] == "sell" and sell["p_sell"] == 0.7 and sell["right"] is False
    assert by(rows, "ETH/USD", 0)["right"] is True     # waited through a 2% drop
    assert by(rows, "ETH/USD", 1)["right"] is False    # bought into a 1% drop
    pending = rows[0]
    assert pending["status"] == "answered" and pending["outcome"] is None and pending["right"] is None
    abstain = by(rows, "BTC/USD", 2)
    assert abstain["outcome"] is not None and abstain["choice"] is None and abstain["right"] is None
    err = by(rows, "ETH/USD", 2)
    assert err["outcome"] is None and err["right"] is None and err["choice"] is None


def test_right_rules():
    assert right("entry", "buy_large", 0.02, 0.015) and not right("entry", "buy_small", 0.01, 0.015)
    assert right("entry", "wait", 0.01, 0.015) and not right("entry", "wait", 0.02, 0.015)
    assert right("manage", "hold", 0.001, 0.015) and right("manage", "sell", -0.001, 0.015)
    assert right("manage", "buy_large", 0.1, 0.015) is None and right(None, None, 0.1, 0.0) is None


def test_load_rows_reads_a_checkout(rows):
    loaded = load_rows(FIXTURE, round_trip=0.015)
    assert [(r["symbol"], r["candle_ts"], r["right"]) for r in loaded] == \
           [(r["symbol"], r["candle_ts"], r["right"]) for r in rows]


def test_load_rows_starts_at_start():
    loaded = load_rows(FIXTURE, start_ms=T0 + H)
    assert loaded and min(r["candle_ts"] for r in loaded) == T0 + H
    assert load_rows(FIXTURE, start_ms=T0 + 30 * 24 * H) == []


def test_load_rows_before_any_outcome(tmp_path):
    (tmp_path / "decisions").mkdir()
    (tmp_path / "decisions" / "2026-10-05.jsonl").write_bytes((FIXTURE / "decisions" / "2026-10-05.jsonl").read_bytes())
    loaded = load_rows(tmp_path)
    assert loaded and all(r["outcome"] is None for r in loaded)


def test_load_rows_needs_a_checkout(tmp_path):
    with pytest.raises(FileNotFoundError, match="git worktree add"):
        load_rows(tmp_path / "nope")
