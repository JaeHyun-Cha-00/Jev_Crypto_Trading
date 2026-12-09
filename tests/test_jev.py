"""JevModel tests. All replay recorded fixtures; none touch the network."""

import json
from pathlib import Path

import pytest

from jevtrade.config import load_config
from jevtrade.decision.base import JevConfig, QuestionSpec
from jevtrade.decision.jev import HttpResponse, JevError, JevModel, build_payload
from jevtrade.state.builder import MarketState, estimate_tokens

FIXTURE = Path(__file__).parent / "fixtures" / "jev" / "btc_live"
PINNED = "typesafe/jev-1.13-20260917"
# The questions the recorded fixture answered (the pre-agent prompt): two Choices and two Nouls.
QS = [
    QuestionSpec(id="direction", instructions="Where will the close be in 4 hours?",
                 options={"up": "up", "flat": "flat", "down": "down"}),
    QuestionSpec(id="regime", instructions="Which regime?",
                 options={"trend_up": "a", "trend_down": "b", "range": "c", "volatile": "d"}),
    QuestionSpec(id="adverse_move", type="noul", instructions="A dip of more than 3%?",
                 options={"true": "yes", "false": "no"}),
    QuestionSpec(id="clear_signal", type="noul", instructions="A clear setup?",
                 options={"true": "yes", "false": "no"}),
]


def _state() -> MarketState:
    text = (FIXTURE / "state.json").read_text().strip()
    return MarketState(text=text, features={}, est_tokens=estimate_tokens(text))


def _body() -> str:
    return (FIXTURE / "response.json").read_text().strip()


class Recorder:
    """Transport stub that replays responses in order and records requests."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, payload, headers, timeout_s):
        self.calls.append({"url": url, "payload": payload, "headers": headers})
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def _model(*responses, **cfg):
    t = Recorder(*responses)
    sleeps = []
    return JevModel(JevConfig(**cfg), transport=t, sleep=sleeps.append), t, sleeps


def test_payload_matches_system_one_schema():
    p = build_payload(PINNED, _state(), QS)
    assert p["model"] == PINNED
    assert isinstance(p["state"], dict) and p["state"]["horizon_bars"] == 4
    assert set(p["questions"]) == {"direction", "regime", "adverse_move", "clear_signal"}
    assert p["questions"]["direction"]["type"] == "choice"
    assert set(p["questions"]["direction"]["criteria"]) == {"up", "flat", "down"}
    assert p["questions"]["adverse_move"]["type"] == "noul"
    assert set(p["questions"]["adverse_move"]["criteria"]) == {"true", "false"}


def test_recorded_response_is_parsed():
    m, t, _ = _model(HttpResponse(200, _body()))
    d = m.decide(_state(), QS)
    assert t.calls[0]["url"] == "https://openrouter.ai/api/v1/systemone"
    assert not d.abstain
    assert d.model == "jev" and d.model_version == PINNED
    assert d.input_hash == _state().input_hash
    assert d.probs["direction"] == {"up": 0.22, "flat": 0.59, "down": 0.19}
    assert d.p("regime", "trend_up") == 0.98
    assert d.probs["adverse_move"] == pytest.approx({"true": 0.32, "false": 0.68})
    assert d.probs["clear_signal"] == pytest.approx({"true": 0.52, "false": 0.48})
    assert d.input_tokens == 1951
    assert d.cost_usd == pytest.approx(8.1942e-05)
    assert d.extra["estimated_cost_usd"] == pytest.approx(1951 * 0.042e-6)
    assert d.extra["served_model"] == PINNED and d.extra["requested_model"] == PINNED
    assert d.extra["answers"]["direction"]["confidence"] == 0.38
    assert json.loads(d.raw_output)["id"] == "gen-dec-1791169343-sLo1dzWs6ws8qa3Ica4W"


def test_call_is_logged_with_version_latency_tokens_cost(caplog):
    m, _, _ = _model(HttpResponse(200, _body()))
    with caplog.at_level("INFO", logger="jevtrade.decision.jev"):
        m.decide(_state(), QS)
    line = caplog.records[-1].getMessage()
    for part in (f"model={PINNED}", f"served={PINNED}", "latency_ms=", "input_tokens=1951",
                 "est_cost_usd=0.00008194"):
        assert part in line


def test_cost_falls_back_to_estimate_without_reported_cost():
    body = json.loads(_body())
    del body["usage"]["cost"]
    m, _, _ = _model(HttpResponse(200, json.dumps(body)))
    d = m.decide(_state(), QS)
    assert d.cost_usd == pytest.approx(1951 * 0.042e-6)


def test_served_version_drift_abstains():
    body = json.loads(_body())
    body["model"] = "typesafe/jev-1.14-20261101"
    m, _, _ = _model(HttpResponse(200, json.dumps(body)))
    d = m.decide(_state(), QS)
    assert d.abstain and "differs from pinned" in d.abstain_reason
    assert d.probs == {} and d.input_tokens == 1951


def test_missing_answer_abstains():
    body = json.loads(_body())
    del body["answers"]["clear_signal"]
    m, _, _ = _model(HttpResponse(200, json.dumps(body)))
    d = m.decide(_state(), QS)
    assert d.abstain and d.abstain_reason == "missing answers: clear_signal"


def test_malformed_body_abstains():
    m, _, _ = _model(HttpResponse(200, "<html>oops</html>"))
    d = m.decide(_state(), QS)
    assert d.abstain and d.abstain_reason.startswith("malformed response")


def test_rate_limit_retries_honoring_retry_after():
    m, t, sleeps = _model(HttpResponse(429, '{"error":{"code":429}}', retry_after=1.5),
                          HttpResponse(200, _body()))
    d = m.decide(_state(), QS)
    assert not d.abstain and len(t.calls) == 2 and sleeps == [1.5]
    assert d.extra["attempts"] == 2


def test_persistent_server_errors_abstain_after_retries():
    m, t, sleeps = _model(*[HttpResponse(502, '{"error":{"code":502}}')] * 3, max_retries=2)
    d = m.decide(_state(), QS)
    assert d.abstain and d.abstain_reason == "request failed: HTTP 502"
    assert len(t.calls) == 3 and sleeps == [1.0, 2.0]


def test_network_error_abstains():
    m, _, _ = _model(TimeoutError("timed out"), max_retries=0)
    d = m.decide(_state(), QS)
    assert d.abstain and "TimeoutError" in d.abstain_reason


@pytest.mark.parametrize("status", [400, 401, 402, 403])
def test_config_and_auth_errors_raise(status):
    m, t, _ = _model(HttpResponse(status, '{"error":{"code":%d}}' % status))
    with pytest.raises(JevError, match=f"HTTP {status}"):
        m.decide(_state(), QS)
    assert len(t.calls) == 1


def test_api_key_only_from_env(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    m, t, _ = _model(HttpResponse(200, _body()), HttpResponse(200, _body()))
    m.decide(_state(), QS)
    assert "Authorization" not in t.calls[0]["headers"]
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    m.decide(_state(), QS)
    assert t.calls[1]["headers"]["Authorization"] == "Bearer test-key"


@pytest.mark.parametrize("alias", ["typesafe/jev-latest", "~typesafe/jev-latest",
                                   "jev-preview", "typesafe/jev-router"])
def test_config_rejects_aliases(alias):
    with pytest.raises(ValueError, match="pinned version"):
        JevConfig(model=alias)


def test_default_config_pins_a_dated_snapshot():
    jev = load_config().decision.jev
    assert jev.model == PINNED
    assert jev.price_per_input_token_usd == pytest.approx(0.042e-6)


def test_noul_is_the_yes_probability_with_derived_gate_confidence():
    # docs.typesafe.ai/primitives/noul: `noul` is P(yes); a Noul has no separate
    # confidence, and |2p - 1| is the documented confidence-style gate.
    m, _, _ = _model(HttpResponse(200, _body()))
    a = m.decide(_state(), QS).extra["answers"]["adverse_move"]
    assert a["noul"] == 0.32 and a["probabilities"]["true"] == 0.32
    assert a["choice"] == "false" and a["confidence"] is None
    assert a["gate_confidence"] == pytest.approx(0.36)


SCORE_Q = QuestionSpec(id="bug_severity", type="score", instructions="How severe is the reported issue?",
                       options={"cosmetic": "Cosmetic; no impact to functionality",
                                "workaround": "Broken or degraded feature, but workaround exists",
                                "blocking": "Blocking issue; no workaround exists"})


def _score_body(score=1.48, probs=None):
    # The response shape from docs.typesafe.ai/primitives/score.
    return json.dumps({"model": PINNED, "answers": {"bug_severity": {
        "type": "score", "score": score, "confidence": 0.28,
        "legend": {"0": "Cosmetic; no impact to functionality",
                   "1": "Broken or degraded feature, but workaround exists",
                   "2": "Blocking issue; no workaround exists"},
        "probabilities": probs or {"0": 0.0, "1": 0.52, "2": 0.48}}},
        "usage": {"input_tokens": 341}})


def test_score_levels_are_sent_as_an_ordered_list():
    p = build_payload(PINNED, _state(), [SCORE_Q])
    assert p["questions"]["bug_severity"]["type"] == "score"
    assert p["questions"]["bug_severity"]["criteria"] == list(SCORE_Q.options.values())


def test_score_answer_maps_levels_to_option_ids():
    m, _, _ = _model(HttpResponse(200, _score_body()))
    d = m.decide(_state(), [SCORE_Q])
    assert not d.abstain
    assert d.probs["bug_severity"] == {"cosmetic": 0.0, "workaround": 0.52, "blocking": 0.48}
    a = d.extra["answers"]["bug_severity"]
    assert a["type"] == "score" and a["score"] == 1.48 and a["confidence"] == 0.28


def test_score_outside_the_levels_abstains():
    m, _, _ = _model(HttpResponse(200, _score_body(score=2.5)))
    d = m.decide(_state(), [SCORE_Q])
    assert d.abstain and "outside 0..2" in d.abstain_reason


def test_score_takes_at_most_ten_levels():
    with pytest.raises(ValueError, match="at most 10"):
        QuestionSpec(id="s", type="score", instructions="?", options={str(i): f"level {i}" for i in range(11)})
