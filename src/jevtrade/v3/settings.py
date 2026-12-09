"""V3's settings: its coins, its two venues and their costs, the size levels, its start.

Fixed before V3's first call (docs/experiments.md, "V3"); change nothing here
during the run.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# Shares of equity a buy or an add can be (Score levels, low to high), and
# shares of a holding a sell can be. Jev's Score can land between two levels.
BUY_LEVELS = (0.01, 0.02, 0.05, 0.10, 0.15, 0.20, 0.30, 0.50, 0.75, 1.00)
SELL_LEVELS = (0.10, 0.20, 0.30, 0.40, 0.50, 0.60, 0.70, 0.80, 0.90, 1.00)


class VenueConfig(BaseModel):
    """One exchange's costs. A fill pays `fee_bps` on its notional and crosses half the bid-ask
    spread, measured from the venue's quotes when the run asks Jev."""

    model_config = ConfigDict(extra="forbid")   # a misspelled key fails loudly
    fee_bps: float = Field(ge=0, lt=10_000)     # taker fee per fill
    # Half-spread for a fill without a live quote (a backfilled hour) and no earlier
    # quote of that coin on this venue to fall back on.
    default_half_spread_bps: float = Field(ge=0, lt=10_000)


class V3Config(BaseModel):
    model_config = ConfigDict(extra="forbid")   # a misspelled key fails loudly
    # The first candle (UTC open) V3 asks about. None: V3 has not started.
    start: datetime | None = None
    weeks: int = Field(6, ge=1)                 # the run's length; the verdict is computed at its end
    symbols: list[str] = Field(default_factory=lambda: ["BTC/USD", "ETH/USD"])
    initial_equity: float = Field(10_000, gt=0)
    min_order_usd: float = Field(1.0, ge=0)     # a smaller buy (cash all but gone) is skipped
    venues: dict[str, VenueConfig] = Field(default_factory=lambda: {
        "coinbase": VenueConfig(fee_bps=90, default_half_spread_bps=10),
        "binance": VenueConfig(fee_bps=10, default_half_spread_bps=5),
    })
    coinbase_url: str = "https://api.exchange.coinbase.com"
    # Binance's public market-data mirror; api.binance.com refuses US addresses (HTTP 451).
    binance_url: str = "https://data-api.binance.vision"
    binance_quote: str = "USDT"                 # BTC/USD trades as BTCUSDT on Binance

    @field_validator("start")
    @classmethod
    def _utc(cls, v: datetime | None) -> datetime | None:
        return v if v is None or v.tzinfo else v.replace(tzinfo=timezone.utc)

    @model_validator(mode="after")
    def _venues(self) -> "V3Config":
        if set(self.venues) != {"coinbase", "binance"}:
            raise ValueError("v3.venues needs exactly coinbase and binance")
        return self

    def start_ms(self) -> int | None:
        return None if self.start is None else int(self.start.timestamp() * 1000)

    def end_ms(self) -> int | None:
        """The first candle after the run: the verdict covers [start, end)."""
        if self.start is None:
            return None
        return int((self.start + timedelta(weeks=self.weeks)).timestamp() * 1000)

    def binance_symbol(self, symbol: str) -> str:
        return symbol.split("/")[0] + self.binance_quote
