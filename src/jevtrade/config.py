"""Typed configuration loaded from YAML.

Secrets never live in YAML: anything sensitive is read from environment
variables at the point of use.
"""

from __future__ import annotations

import os
import warnings
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .data.timeframes import PAGE_CAP
from .forward.settings import ForwardLogConfig, JevPaperConfig
from .decision.base import DecisionConfig
from .features.settings import FeatureConfig
from .state.core import StateConfig
from .v3.settings import V3Config

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "default.yaml"


def default_config_path() -> Path:
    """$JEVTRADE_CONFIG, else the repo's config/default.yaml: next to the source in a
    checkout or editable install, else under the working directory (a regular
    `pip install .` puts this file in site-packages)."""
    env = os.environ.get("JEVTRADE_CONFIG")
    if env:
        return Path(env)
    cwd = Path.cwd() / "config" / "default.yaml"
    return DEFAULT_CONFIG_PATH if DEFAULT_CONFIG_PATH.exists() or not cwd.exists() else cwd


class DataConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")   # a misspelled key fails loudly

    # ccxt exchange id: Coinbase Exchange (api.exchange.coinbase.com), whose public
    # candles page back through full hourly history. The trades fill at Coinbase's
    # own prices, so no other exchange is supported.
    exchange: Literal["coinbaseexchange"] = "coinbaseexchange"
    symbols: list[str] = Field(default_factory=lambda: ["BTC/USD", "ETH/USD"])
    timeframe: str = "1h"
    page_limit: int = Field(PAGE_CAP, ge=1, le=PAGE_CAP)   # candles per request
    # Honour HTTPS_PROXY / REQUESTS_CA_BUNDLE env vars (ccxt ignores them by default).
    requests_trust_env: bool = True

    @field_validator("symbols")
    @classmethod
    def _non_empty(cls, v: list[str]) -> list[str]:
        if not v:
            raise ValueError("at least one symbol is required")
        return v


class AppConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")   # a misspelled key fails loudly

    data: DataConfig = Field(default_factory=DataConfig)
    features: FeatureConfig = Field(default_factory=FeatureConfig)
    state: StateConfig = Field(default_factory=StateConfig)
    decision: DecisionConfig = Field(default_factory=DecisionConfig)
    forward_log: ForwardLogConfig = Field(default_factory=ForwardLogConfig)
    jev_paper: JevPaperConfig = Field(default_factory=JevPaperConfig)
    # Which version the hourly collector runs: v2 (jev_paper, one account) or v3
    # (two venue accounts, see `v3` and docs/experiments.md).
    experiment: Literal["v2", "v3"] = "v2"
    v3: V3Config = Field(default_factory=V3Config)


def load_config(path: str | Path | None = None) -> AppConfig:
    p = Path(path) if path else default_config_path()
    if not p.exists():
        if path or os.environ.get("JEVTRADE_CONFIG"):
            raise FileNotFoundError(f"config file not found: {p}")
        warnings.warn(f"no config at {p}; using built-in defaults (BTC/ETH only)", stacklevel=2)
    raw = yaml.safe_load(p.read_text()) if p.exists() else {}
    return AppConfig.model_validate(raw or {})
