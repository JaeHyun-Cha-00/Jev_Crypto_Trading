"""The README's results table: built from the log, written between its markers only."""

import pytest

from jevtrade.config import AppConfig
from jevtrade.forward import report
from jevtrade.forward.log import load_rows
from test_forward import FIXTURE


def cfg() -> AppConfig:
    return AppConfig.model_validate({"data": {"symbols": ["BTC/USD", "ETH/USD"]}})


def fixture_rows():
    return load_rows(FIXTURE)


def test_table_compares_jev_with_the_baselines():
    block = report.table(fixture_rows(), cfg(), now=0)
    assert block.startswith(report.START) and block.endswith(report.END)
    assert "| | Jev | BTC buy & hold | Equal-weight buy & hold (2 coins) |" in block
    for label in ("Balance", "Last 24 hours", "Last 7 days", "Worst drawdown"):
        assert f"| {label} |" in block
    # The fixture spans a few hours: no 24-hour or 7-day change yet.
    assert "| Last 24 hours | – | – | – |" in block
    assert "closed 1 trades" in block and "1970-01-01 00:00 UTC" in block
    # The account runs at the configured 0.60% taker fee; the table also prices today's 0.90%.
    assert "pay a 0.60% taker fee" in block and "at today's 0.90% Jev's account would be $" in block


def test_no_counterfactual_once_the_fee_is_current():
    c = cfg()
    c.jev_paper.fee_bps = report.CURRENT_TAKER_BPS
    assert "at today's" not in report.table(fixture_rows(), c, now=0)


def test_buy_and_hold_is_fully_invested_and_never_trades():
    from jevtrade.forward.agent import by_hour

    c = cfg()
    hours = by_hour(fixture_rows())
    a = report.buy_and_hold(hours, {"BTC/USD", "ETH/USD"}, c.jev_paper, 3_600_000)
    assert set(a.holdings) == {"BTC/USD", "ETH/USD"} and a.trades == []
    assert len(a.curve) == len(hours) and a.cash < 0.01 * c.jev_paper.initial_equity


def test_empty_log():
    assert "No hours tracked yet" in report.table([], cfg(), now=0)


def test_update_replaces_only_the_block(tmp_path):
    readme = tmp_path / "README.md"
    readme.write_text(f"# Title\n\nbefore\n{report.START}\nold\n{report.END}\nafter\n")
    block = f"{report.START}\nnew $1 \\1\n{report.END}"   # replacement text is literal
    assert report.update(readme, block) is True
    assert readme.read_text() == f"# Title\n\nbefore\n{block}\nafter\n"
    assert report.update(readme, block) is False


def test_update_needs_the_markers(tmp_path):
    readme = tmp_path / "README.md"
    readme.write_text("# no markers\n")
    with pytest.raises(SystemExit, match="no <!-- jev-stats:start -->"):
        report.update(readme, "x")
