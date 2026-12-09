# Jev's V3 prompt

Prompt version **`v3`**, generated from `src/jevtrade/v3/prompt.py`
(`python -m jevtrade.v3.prompt > docs/jev_prompt_v3.md`; `tests/test_v3_prompt.py` checks
that this file matches). Every hour, for each coin and each venue account (Coinbase and
Binance), Jev is asked one request: `entry` and `entry_size` for a coin the account doesn't
hold, or `manage`, `sell_size` and `add_size` for one it holds. See docs/experiments.md (V3).

## State

| Field | What it holds |
| :- | :- |
| `mandate` | The standing instructions below, the same for every call |
| `market` | The coin's anonymized market state (`state/builder.py`): no dates, prices or tickers |
| `account` | `cash_pct_of_equity` and `assets_held` of this venue account |
| `position` | `null` when the account doesn't hold the coin; otherwise `hours_held` (since the first buy), `return_since_buy_pct` (against the average buy price, before costs), `best_since_buy_pct`, `worst_since_buy_pct` and `share_of_equity_pct` |
| `costs` | This venue's costs for this coin: `fee_pct`, `half_spread_pct` (measured from the venue's quotes), `per_trade_pct` and `round_trip_pct` |

For example, Coinbase's 0.90% fee and a 0.025% half-spread give `costs` = `{"fee_pct": 0.9, "half_spread_pct": 0.025, "per_trade_pct": 0.925, "round_trip_pct": 1.85}`.

## Mandate

> You run a long-only spot crypto account and decide for one asset at a time, once an hour, just after each 1h bar closes. You can only buy the asset with cash and hold it, or sell it back to cash: no shorting, no leverage. Every buy and every sell costs money: the exchange's fee plus half the bid-ask spread, as a percent of the amount traded. `costs` gives them for this asset on your exchange: `per_trade_pct` for one buy or one sell, and `round_trip_pct` for a buy and a later sell. Your goal is the account's profit after costs; trading has no value in itself. Buy or add only when you expect the move to more than repay the costs, and sell only when holding no longer pays. Nothing else will sell for you: there is no stop-loss and no time limit, so what you hold stays until you sell it.

## Questions

For a coin the account doesn't hold:

### `entry` (Choice)

**Instructions:** You do not hold this asset (`position` is null). Under the mandate in `mandate`, and given the asset's `market` state, your `account` and the `costs` of trading it, do you buy it now?

**Criteria:**

- `buy`: Buy it now: you expect the move to more than repay a round trip of its costs.
- `wait`: Do not buy it now: no edge large enough to repay the costs, or the setup is unclear.

### `entry_size` (Score)

**Instructions:** Suppose you buy this asset now. Under the mandate in `mandate`, and given its `market` state, your `account` and the `costs`, how much of the account's equity should the buy be? Answer as if buying, whatever you decide about buying.

**Levels** (low to high; the answer can fall between two):

0. Buy about 1% of the account's equity
1. Buy about 2% of the account's equity
2. Buy about 5% of the account's equity
3. Buy about 10% of the account's equity
4. Buy about 15% of the account's equity
5. Buy about 20% of the account's equity
6. Buy about 30% of the account's equity
7. Buy about 50% of the account's equity
8. Buy about 75% of the account's equity
9. Buy all of the account's equity (100%)

For a coin it holds:

### `manage` (Choice)

**Instructions:** You hold this asset (see `position`). Under the mandate in `mandate`, and given the asset's `market` state, your `position`, your `account` and the `costs` of trading it, do you keep the position as it is, sell some or all of it, or buy more of it now?

**Criteria:**

- `hold`: Keep it as it is: the reason to own it still stands, and neither selling nor adding should pay more after costs. A pullback or a quiet stretch that doesn't break that reason is not a reason to sell.
- `sell`: Sell some or all of it now: the reason to own it has weakened or broken, or the gain to expect no longer justifies the risk of holding this much.
- `add`: Buy more of it now: the reason to own it has strengthened, and more of it should repay the costs of buying.

### `sell_size` (Score)

**Instructions:** Suppose you sell some of this asset now. Under the mandate in `mandate`, and given its `market` state, your `position`, your `account` and the `costs`, how much of the position should you sell? Answer as if selling, whatever you decide about selling.

**Levels** (low to high; the answer can fall between two):

0. Sell about 10% of the position
1. Sell about 20% of the position
2. Sell about 30% of the position
3. Sell about 40% of the position
4. Sell about 50% of the position
5. Sell about 60% of the position
6. Sell about 70% of the position
7. Sell about 80% of the position
8. Sell about 90% of the position
9. Sell all of the position (100%)

### `add_size` (Score)

**Instructions:** Suppose you buy more of this asset now. Under the mandate in `mandate`, and given its `market` state, your `position`, your `account` and the `costs`, how much more should you buy, as a share of the account's equity? Answer as if adding, whatever you decide about adding.

**Levels** (low to high; the answer can fall between two):

0. Buy more: about 1% of the account's equity
1. Buy more: about 2% of the account's equity
2. Buy more: about 5% of the account's equity
3. Buy more: about 10% of the account's equity
4. Buy more: about 15% of the account's equity
5. Buy more: about 20% of the account's equity
6. Buy more: about 30% of the account's equity
7. Buy more: about 50% of the account's equity
8. Buy more: about 75% of the account's equity
9. Buy more: all of the account's equity (100%)

## How the account executes an hour

1. Every `sell` fills first: `sell_size` of the position (all of it at the top level).
2. Then every `buy` and `add`, the most probable first (the action's probability), at
   `entry_size` or `add_size` of the equity after the sells, cut to the cash left. There is no
   other cap.
3. `wait`, `hold`, an abstain or a failed call does nothing.

A fill on the newest hour is at the venue's mid price when Jev was asked, plus or minus the
half-spread, and pays the venue's fee; a backfilled hour fills at the candle's close with the
coin's last measured half-spread on that venue.
