"""The prompt V3 asks Jev with: a mandate, the market, the account, the position and the costs.

One request per coin, venue account and hour. A coin the account doesn't hold
gets `entry` (buy or wait) and `entry_size` (how much); one it holds gets
`manage` (hold, sell or add), `sell_size` and `add_size`. Whether to trade and
how much are separate questions so the buy probability isn't split across
sizes (V2's problem, docs/experiments.md). The size questions are asked
whatever the action answer is, each stating its premise; code uses the one the
action calls for.

The costs are data, not text: the mandate says what they mean and the
`costs` field gives this venue's numbers for this coin, so both venue accounts
read the same words. `PROMPT_VERSION` names the wording; docs/jev_prompt_v3.md
is generated from this module (`python -m jevtrade.v3.prompt > docs/jev_prompt_v3.md`)
and tests/test_v3_prompt.py checks the two match.
"""

from __future__ import annotations

import json

from ..decision.agent import View
from ..decision.base import QuestionSpec
from ..state.core import MarketState, estimate_tokens
from .settings import BUY_LEVELS, SELL_LEVELS

PROMPT_VERSION = "v3"

MANDATE = (
    "You run a long-only spot crypto account and decide for one asset at a time, once an hour, just after "
    "each 1h bar closes. You can only buy the asset with cash and hold it, or sell it back to cash: no "
    "shorting, no leverage. Every buy and every sell costs money: the exchange's fee plus half the bid-ask "
    "spread, as a percent of the amount traded. `costs` gives them for this asset on your exchange: "
    "`per_trade_pct` for one buy or one sell, and `round_trip_pct` for a buy and a later sell. Your goal is "
    "the account's profit after costs; trading has no value in itself. Buy or add only when you expect the "
    "move to more than repay the costs, and sell only when holding no longer pays. Nothing else will sell "
    "for you: there is no stop-loss and no time limit, so what you hold stays until you sell it."
)


def _pct(f: float) -> str:
    return f"{f * 100:g}%"


def _buy_levels(what: str) -> dict[str, str]:
    return {f"{_pct(f)}": (f"{what} all of the account's equity (100%)" if f == 1
                           else f"{what} about {_pct(f)} of the account's equity") for f in BUY_LEVELS}


ENTRY = QuestionSpec(
    id="entry",
    instructions=("You do not hold this asset (`position` is null). Under the mandate in `mandate`, and given "
                  "the asset's `market` state, your `account` and the `costs` of trading it, do you buy it now?"),
    options={
        "buy": "Buy it now: you expect the move to more than repay a round trip of its costs.",
        "wait": "Do not buy it now: no edge large enough to repay the costs, or the setup is unclear.",
    },
)

ENTRY_SIZE = QuestionSpec(
    id="entry_size",
    type="score",
    instructions=("Suppose you buy this asset now. Under the mandate in `mandate`, and given its `market` "
                  "state, your `account` and the `costs`, how much of the account's equity should the buy "
                  "be? Answer as if buying, whatever you decide about buying."),
    options=_buy_levels("Buy"),
)

MANAGE = QuestionSpec(
    id="manage",
    instructions=("You hold this asset (see `position`). Under the mandate in `mandate`, and given the asset's "
                  "`market` state, your `position`, your `account` and the `costs` of trading it, do you keep "
                  "the position as it is, sell some or all of it, or buy more of it now?"),
    options={
        "hold": "Keep it as it is: the reason to own it still stands, and neither selling nor adding should "
                "pay more after costs. A pullback or a quiet stretch that doesn't break that reason is not a "
                "reason to sell.",
        "sell": "Sell some or all of it now: the reason to own it has weakened or broken, or the gain to "
                "expect no longer justifies the risk of holding this much.",
        "add": "Buy more of it now: the reason to own it has strengthened, and more of it should repay the "
               "costs of buying.",
    },
)

SELL_SIZE = QuestionSpec(
    id="sell_size",
    type="score",
    instructions=("Suppose you sell some of this asset now. Under the mandate in `mandate`, and given its "
                  "`market` state, your `position`, your `account` and the `costs`, how much of the position "
                  "should you sell? Answer as if selling, whatever you decide about selling."),
    options={_pct(f): ("Sell all of the position (100%)" if f == 1 else f"Sell about {_pct(f)} of the position")
             for f in SELL_LEVELS},
)

ADD_SIZE = QuestionSpec(
    id="add_size",
    type="score",
    instructions=("Suppose you buy more of this asset now. Under the mandate in `mandate`, and given its "
                  "`market` state, your `position`, your `account` and the `costs`, how much more should you "
                  "buy, as a share of the account's equity? Answer as if adding, whatever you decide about "
                  "adding."),
    options=_buy_levels("Buy more:"),
)

QUESTIONS = {"entry": [ENTRY, ENTRY_SIZE], "manage": [MANAGE, SELL_SIZE, ADD_SIZE]}


def costs(fee_bps: float, half_spread_bps: float) -> dict:
    """The `costs` field: one fill pays the fee plus half the spread, a round trip twice that."""
    per = (fee_bps + half_spread_bps) / 100
    return {"fee_pct": round(fee_bps / 100, 4), "half_spread_pct": round(half_spread_bps / 100, 4),
            "per_trade_pct": round(per, 4), "round_trip_pct": round(2 * per, 4)}


def state(market: MarketState, view: View, cost: dict) -> MarketState:
    """What Jev is shown: the mandate, the coin's anonymized market state, the account, the position, the costs."""
    m = json.loads(market.text)
    m.pop("horizon_bars", None)   # the old direction question's horizon; Jev picks its own
    st = {"mandate": MANDATE, "market": m, **view.as_dict(), "costs": cost}
    text = json.dumps(st, separators=(",", ":"))
    return MarketState(text=text, features=market.features, est_tokens=estimate_tokens(text))


def level_value(levels: tuple[float, ...], score: float) -> float:
    """The size a Score answer means: `score` is a position on `levels` (0 to len-1), possibly between
    two levels, so the value is interpolated linearly between them."""
    if not 0 <= score <= len(levels) - 1:
        raise ValueError(f"score {score} outside 0..{len(levels) - 1}")
    lo = int(score)
    if lo == len(levels) - 1:
        return levels[-1]
    return levels[lo] + (levels[lo + 1] - levels[lo]) * (score - lo)


def doc() -> str:
    """docs/jev_prompt_v3.md: the prompt exactly as sent."""
    def q(spec: QuestionSpec) -> str:
        head = f"### `{spec.id}` ({spec.type.capitalize()})\n\n**Instructions:** {spec.instructions}\n\n"
        if spec.type == "score":
            body = "**Levels** (low to high; the answer can fall between two):\n\n" + "\n".join(
                f"{i}. {v}" for i, v in enumerate(spec.options.values()))
        else:
            body = "**Criteria:**\n\n" + "\n".join(f"- `{k}`: {v}" for k, v in spec.options.items())
        return head + body + "\n"
    example = costs(90, 2.5)
    return "\n".join([
        "# Jev's V3 prompt",
        "",
        f"Prompt version **`{PROMPT_VERSION}`**, generated from `src/jevtrade/v3/prompt.py`",
        "(`python -m jevtrade.v3.prompt > docs/jev_prompt_v3.md`; `tests/test_v3_prompt.py` checks",
        "that this file matches). Every hour, for each coin and each venue account (Coinbase and",
        "Binance), Jev is asked one request: `entry` and `entry_size` for a coin the account doesn't",
        "hold, or `manage`, `sell_size` and `add_size` for one it holds. See docs/experiments.md (V3).",
        "",
        "## State",
        "",
        "| Field | What it holds |",
        "| :- | :- |",
        "| `mandate` | The standing instructions below, the same for every call |",
        "| `market` | The coin's anonymized market state (`state/builder.py`): no dates, prices or tickers |",
        "| `account` | `cash_pct_of_equity` and `assets_held` of this venue account |",
        "| `position` | `null` when the account doesn't hold the coin; otherwise `hours_held` (since the first "
        "buy), `return_since_buy_pct` (against the average buy price, before costs), `best_since_buy_pct`, "
        "`worst_since_buy_pct` and `share_of_equity_pct` |",
        "| `costs` | This venue's costs for this coin: `fee_pct`, `half_spread_pct` (measured from the venue's "
        "quotes), `per_trade_pct` and `round_trip_pct` |",
        "",
        f"For example, Coinbase's 0.90% fee and a 0.025% half-spread give `costs` = `{json.dumps(example)}`.",
        "",
        "## Mandate",
        "",
        f"> {MANDATE}",
        "",
        "## Questions",
        "",
        "For a coin the account doesn't hold:",
        "",
        q(ENTRY), q(ENTRY_SIZE),
        "For a coin it holds:",
        "",
        q(MANAGE), q(SELL_SIZE), q(ADD_SIZE),
        "## How the account executes an hour",
        "",
        "1. Every `sell` fills first: `sell_size` of the position (all of it at the top level).",
        "2. Then every `buy` and `add`, the most probable first (the action's probability), at",
        "   `entry_size` or `add_size` of the equity after the sells, cut to the cash left. There is no",
        "   other cap.",
        "3. `wait`, `hold`, an abstain or a failed call does nothing.",
        "",
        "A fill on the newest hour is at the venue's mid price when Jev was asked, plus or minus the",
        "half-spread, and pays the venue's fee; a backfilled hour fills at the candle's close with the",
        "coin's last measured half-spread on that venue.",
        "",
    ])


if __name__ == "__main__":
    print(doc(), end="")
