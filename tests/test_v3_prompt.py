"""V3's prompt: the doc matches what is sent, costs are data, sizes interpolate."""

import json
from pathlib import Path

import pytest

from jevtrade.decision.agent import View
from jevtrade.decision.jev import build_payload
from jevtrade.state.core import MarketState
from jevtrade.v3 import prompt
from jevtrade.v3.settings import BUY_LEVELS, SELL_LEVELS


def test_doc_is_generated_from_the_prompt():
    doc = (Path(__file__).parents[1] / "docs" / "jev_prompt_v3.md").read_text()
    assert doc == prompt.doc(), "regenerate: python -m jevtrade.v3.prompt > docs/jev_prompt_v3.md"


def test_the_mandate_quotes_no_cost_numbers():
    # Both venue accounts read the same words; their costs differ only in `costs`.
    assert not any(ch.isdigit() for ch in prompt.MANDATE.replace("1h bar", ""))
    assert "`costs`" in prompt.MANDATE and "round_trip_pct" in prompt.MANDATE


def test_questions_split_whether_from_how_much():
    assert [q.id for q in prompt.QUESTIONS["entry"]] == ["entry", "entry_size"]
    assert [q.id for q in prompt.QUESTIONS["manage"]] == ["manage", "sell_size", "add_size"]
    assert set(prompt.ENTRY.options) == {"buy", "wait"} and set(prompt.MANAGE.options) == {"hold", "sell", "add"}
    for q in (prompt.ENTRY_SIZE, prompt.SELL_SIZE, prompt.ADD_SIZE):
        assert q.type == "score" and len(q.options) == 10 and "Suppose" in q.instructions
    assert list(prompt.ENTRY_SIZE.options.values())[-1] == "Buy all of the account's equity (100%)"
    assert list(prompt.SELL_SIZE.options.values())[-1] == "Sell all of the position (100%)"


def test_payload_sends_score_levels_in_order():
    st = MarketState("{}", {}, 1)
    p = build_payload("m", st, prompt.QUESTIONS["entry"])
    assert p["questions"]["entry_size"]["criteria"][0] == "Buy about 1% of the account's equity"
    assert p["questions"]["entry"]["criteria"] == prompt.ENTRY.options


def test_costs_field():
    assert prompt.costs(90, 2.5) == {"fee_pct": 0.9, "half_spread_pct": 0.025, "per_trade_pct": 0.925,
                                     "round_trip_pct": 1.85}


def test_state_carries_the_costs_last():
    market = MarketState(json.dumps({"description": "d", "horizon_bars": 24, "current": {"ret_1": 0.1}}), {}, 10)
    view = View({"cash_pct_of_equity": 100.0, "assets_held": 0}, None)
    st = json.loads(prompt.state(market, view, prompt.costs(10, 4)).text)
    assert list(st) == ["mandate", "market", "account", "position", "costs"]
    assert "horizon_bars" not in st["market"] and st["costs"]["round_trip_pct"] == 0.28


def test_level_value_interpolates():
    assert prompt.level_value(BUY_LEVELS, 0) == 0.01 and prompt.level_value(BUY_LEVELS, 9) == 1.0
    assert prompt.level_value(BUY_LEVELS, 2.5) == pytest.approx(0.075)        # between 5% and 10%
    assert prompt.level_value(SELL_LEVELS, 4.0) == pytest.approx(0.5)
    with pytest.raises(ValueError):
        prompt.level_value(BUY_LEVELS, 9.5)
