"""Testes da camada anti-perda obrigatória do SNIPER e do benchmark Triple-Barrier sombra."""

from __future__ import annotations

import base64
import json
import math
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import build_app
from app.sniper_risk_guard import (
    GOVERNANCE,
    SniperRiskConfig,
    SniperRiskGuard,
    clamp_multiplier,
    stake_multiplier_for_streak,
)
from app.store import Store
from app import triple_barrier_shadow as tbs

REAL_CANDLES = Path("/workspace/gb156-forensic/real_candles.json")
T0 = 1_798_400_000_000  # instante fixo (UTC) para determinismo
HOUR = 3_600_000


def _guard(tmp_path, **kw) -> SniperRiskGuard:
    return SniperRiskGuard(tmp_path / "risk.db", SniperRiskConfig(**kw))


def _ok(g: SniperRiskGuard, now=T0, **kw):
    args = dict(symbol="BTCUSDT", interval="5m", direction="CALL", payout=0.90, p_lcb=0.62, now_ms=now)
    args.update(kw)
    return g.evaluate_entry(**args)


def _auth():
    token = base64.b64encode(b"titan:testpass123").decode()
    return {"Authorization": f"Basic {token}"}


# ---------------------------------------------------------------- baseline
def test_all_gates_pass_allows_base_stake(tmp_path):
    g = _guard(tmp_path)
    d = _ok(g)
    assert d.allowed is True
    assert d.reason_codes == ["ALL_GATES_PASSED"]
    assert d.stake_multiplier == 1.0
    assert d.stake_usd == 1.0
    assert d.snapshot["DECISION"] == "AGUARDAR"
    assert d.snapshot["REAL_ORDERS"] == 0
    assert d.snapshot["cost"] == "R$ 0"


def test_normal_mode_is_not_evaluated_by_sniper_guard(tmp_path):
    g = _guard(tmp_path)
    d = _ok(g, mode="NORMAL")
    assert d.allowed is False
    assert "NOT_APPLICABLE_NORMAL_MODE_UNAFFECTED" in d.reason_codes


# ---------------------------------------------------------------- gate 1
def test_payout_below_088_veto(tmp_path):
    g = _guard(tmp_path)
    d = _ok(g, payout=0.85)
    assert d.allowed is False and "PAYOUT_BELOW_MIN" in d.reason_codes


def test_payout_unavailable_abstains(tmp_path):
    g = _guard(tmp_path)
    d = _ok(g, payout=None)
    assert d.allowed is False and "PAYOUT_UNAVAILABLE" in d.reason_codes


def test_min_payout_cannot_be_configured_below_085():
    with pytest.raises(ValueError):
        SniperRiskConfig(min_payout=0.80)


def test_ev_lcb_not_positive_veto(tmp_path):
    # payout 0.60 daria EV negativo, mas aqui payout passa; usamos p_lcb baixo com payout alto:
    # p=0.50, payout 0.90 -> EV = 0.45 - 0.50 = -0.05
    g = _guard(tmp_path, min_p_lcb=0.40)
    d = _ok(g, payout=0.90, p_lcb=0.50)
    assert d.allowed is False and "EV_LCB_NOT_POSITIVE_CALL" in d.reason_codes


def test_p_lcb_below_058_veto_per_direction(tmp_path):
    g = _guard(tmp_path)
    dc = _ok(g, direction="CALL", p_lcb=0.57)
    dp = _ok(g, direction="PUT", p_lcb=0.579)
    assert dc.allowed is False and "P_LCB_BELOW_TARGET_CALL" in dc.reason_codes
    assert dp.allowed is False and "P_LCB_BELOW_TARGET_PUT" in dp.reason_codes
    assert _ok(g, direction="PUT", p_lcb=0.60).allowed is True


def test_p_lcb_unavailable_abstains(tmp_path):
    g = _guard(tmp_path)
    d = _ok(g, p_lcb=None)
    assert d.allowed is False and "P_LCB_UNAVAILABLE" in d.reason_codes


def test_confluence_incomplete_veto(tmp_path):
    g = _guard(tmp_path)
    d = _ok(g, confluence_ok=False)
    assert d.allowed is False and "CONFLUENCE_INCOMPLETE" in d.reason_codes


# ---------------------------------------------------------------- gate 2
def test_daily_max_loss_breaker(tmp_path):
    g = _guard(tmp_path)  # 3% de $20 = $0.60
    g.record_outcome(symbol="ETHUSDT", interval="5m", direction="PUT", outcome="LOSS", stake_usd=0.6, payout=0.9, entry_ms=T0, settled_ms=T0 + 1)
    d = _ok(g, now=T0 + 2)
    assert d.allowed is False and "DAILY_MAX_LOSS_BREAKER" in d.reason_codes
    # Próximo dia UTC: breaker diário reinicia
    d2 = _ok(g, now=T0 + 24 * HOUR)
    assert "DAILY_MAX_LOSS_BREAKER" not in d2.reason_codes


def test_daily_loss_dollar_cap_configurable(tmp_path):
    g = _guard(tmp_path, max_daily_loss_usd=1.0, max_consecutive_losses=5)
    g.record_outcome(symbol="ETHUSDT", interval="5m", direction="PUT", outcome="LOSS", stake_usd=0.9, payout=0.9, entry_ms=T0, settled_ms=T0 + 1)
    assert "DAILY_MAX_LOSS_BREAKER" not in _ok(g, now=T0 + 2).reason_codes
    g.record_outcome(symbol="ETHUSDT", interval="5m", direction="PUT", outcome="LOSS", stake_usd=0.2, payout=0.9, entry_ms=T0, settled_ms=T0 + 3)
    assert "DAILY_MAX_LOSS_BREAKER" in _ok(g, now=T0 + 4).reason_codes


# ---------------------------------------------------------------- gate 3
def test_trailing_drawdown_breaker_latches_until_review(tmp_path):
    g = _guard(tmp_path, max_daily_loss_pct=0.90, max_consecutive_losses=10)
    # Sobe para 24, depois cai 10% do pico (>= 2.4)
    for k in range(4):
        g.record_outcome(symbol="BTCUSDT", interval="5m", direction="CALL", outcome="WIN", stake_usd=1.0, payout=1.0, entry_ms=T0, settled_ms=T0 + k)
    for k in range(3):
        g.record_outcome(symbol="BTCUSDT", interval="5m", direction="CALL", outcome="LOSS", stake_usd=1.0, payout=1.0, entry_ms=T0, settled_ms=T0 + 10 + k)
    d = _ok(g, now=T0 + 20)
    assert d.allowed is False and "TRAILING_DRAWDOWN_BREAKER" in d.reason_codes
    assert g.status(T0 + 20)["circuit_breakers"]["trailing_drawdown"]["tripped"] is True
    g.review_reset_trailing(T0 + 21)
    assert "TRAILING_DRAWDOWN_BREAKER" not in _ok(g, now=T0 + 22).reason_codes


# ---------------------------------------------------------------- gate 4 + 6
def test_loss_streak_pause_default_two(tmp_path):
    g = _guard(tmp_path, max_daily_loss_pct=0.90)
    g.record_outcome(symbol="BTCUSDT", interval="5m", direction="CALL", outcome="LOSS", stake_usd=0.1, payout=0.9, entry_ms=T0, settled_ms=T0 + 1)
    g.record_outcome(symbol="BTCUSDT", interval="5m", direction="CALL", outcome="LOSS", stake_usd=0.1, payout=0.9, entry_ms=T0, settled_ms=T0 + 2)
    d = _ok(g, now=T0 + 3)
    assert d.allowed is False and "LOSS_STREAK_COOLDOWN" in d.reason_codes
    assert d.stake_multiplier == 0.0
    # Depois do cooldown de 30 min, religa
    d2 = _ok(g, now=T0 + 3 + 30 * 60_000)
    assert "LOSS_STREAK_COOLDOWN" not in d2.reason_codes
    assert d2.allowed is True and d2.stake_multiplier == 1.0


def test_deleveraging_ladder_never_above_one(tmp_path):
    assert [stake_multiplier_for_streak(k) for k in range(5)] == [1.0, 0.5, 0.25, 0.0, 0.0]
    assert clamp_multiplier(2.0) == 1.0
    assert clamp_multiplier(math.nan) == 0.0
    g = _guard(tmp_path, max_consecutive_losses=3, max_daily_loss_pct=0.90)
    seen = [_ok(g, now=T0).stake_multiplier]
    for k in range(1, 4):
        g.record_outcome(symbol="BTCUSDT", interval="5m", direction="CALL", outcome="LOSS", stake_usd=0.1, payout=0.9, entry_ms=T0, settled_ms=T0 + k)
        seen.append(_ok(g, now=T0 + 10 + k).stake_multiplier)
    assert seen == [1.0, 0.5, 0.25, 0.0]
    assert all(m <= 1.0 for m in seen)
    # Ganho volta no máximo à stake base
    (tmp_path / "b").mkdir()
    g2 = _guard(tmp_path / "b", max_consecutive_losses=3)
    g2.record_outcome(symbol="BTCUSDT", interval="5m", direction="CALL", outcome="LOSS", stake_usd=0.1, payout=0.9, entry_ms=T0, settled_ms=T0 + 1)
    g2.record_outcome(symbol="BTCUSDT", interval="5m", direction="CALL", outcome="WIN", stake_usd=0.1, payout=0.9, entry_ms=T0, settled_ms=T0 + 2)
    assert _ok(g2, now=T0 + 3).stake_multiplier == 1.0


def test_record_outcome_rejects_stake_above_base(tmp_path):
    g = _guard(tmp_path)
    with pytest.raises(ValueError):
        g.record_outcome(symbol="BTCUSDT", interval="5m", direction="CALL", outcome="LOSS", stake_usd=2.0, payout=0.9, entry_ms=T0)


# ---------------------------------------------------------------- gate 5
def test_negative_expectancy_bucket_veto(tmp_path):
    g = _guard(tmp_path, max_consecutive_losses=100, max_daily_loss_pct=0.99, trailing_drawdown_pct=0.99)
    hour_ms = T0
    for k in range(10):
        outcome = "WIN" if k < 3 else "LOSS"
        g.record_outcome(symbol="ADAUSDT", interval="15m", direction="CALL", outcome=outcome, stake_usd=0.01, payout=0.9, entry_ms=hour_ms, settled_ms=hour_ms + k)
    d = _ok(g, symbol="ADAUSDT", interval="15m", direction="CALL", now=hour_ms + 20)
    assert d.allowed is False and "NEGATIVE_EXPECTANCY_BUCKET_VETO" in d.reason_codes
    # PUT no mesmo ativo/hora é bucket separado e não é vetado
    dp = _ok(g, symbol="ADAUSDT", interval="15m", direction="PUT", now=hour_ms + 20)
    assert "NEGATIVE_EXPECTANCY_BUCKET_VETO" not in dp.reason_codes
    # Outra hora UTC é bucket separado
    dh = _ok(g, symbol="ADAUSDT", interval="15m", direction="CALL", now=hour_ms + 20 + HOUR)
    assert "NEGATIVE_EXPECTANCY_BUCKET_VETO" not in dh.reason_codes
    st = g.status(hour_ms + 20)
    assert len(st["vetoed_buckets"]) == 1
    assert st["vetoed_buckets"][0]["symbol"] == "ADAUSDT"


def test_bucket_below_min_samples_not_vetoed(tmp_path):
    g = _guard(tmp_path, max_consecutive_losses=100, max_daily_loss_pct=0.99)
    for k in range(9):
        g.record_outcome(symbol="ADAUSDT", interval="15m", direction="CALL", outcome="LOSS", stake_usd=0.001, payout=0.9, entry_ms=T0, settled_ms=T0 + k)
    b = g.bucket_stats("ADAUSDT", "15m", "CALL", g.status(T0)["buckets"][0]["hour_utc"], 0.9)
    assert b["status"] == "INSUFFICIENT_SAMPLE" and b["veto"] is False


# ---------------------------------------------------------------- gate 7
def test_daily_stop_win_lock(tmp_path):
    g = _guard(tmp_path)  # +10% de $20 = $2.00
    for k in range(3):
        g.record_outcome(symbol="BTCUSDT", interval="5m", direction="CALL", outcome="WIN", stake_usd=1.0, payout=0.9, entry_ms=T0, settled_ms=T0 + k)
    d = _ok(g, now=T0 + 5)
    assert d.allowed is False and "DAILY_STOP_WIN_LOCK" in d.reason_codes
    assert "DAILY_STOP_WIN_LOCK" not in _ok(g, now=T0 + 24 * HOUR).reason_codes


def test_state_persists_across_instances(tmp_path):
    g = _guard(tmp_path, max_daily_loss_pct=0.90)
    g.record_outcome(symbol="BTCUSDT", interval="5m", direction="CALL", outcome="LOSS", stake_usd=0.1, payout=0.9, entry_ms=T0, settled_ms=T0 + 1)
    g.close()
    g2 = _guard(tmp_path, max_daily_loss_pct=0.90)
    assert g2.status(T0 + 2)["circuit_breakers"]["loss_streak"]["consecutive_losses"] == 1
    assert g2.status(T0 + 2)["deleveraging"]["current_multiplier"] == 0.5


def test_governance_constants():
    assert GOVERNANCE["MARTINGALE"] == "1.0x_HARD_BLOCKED"
    assert GOVERNANCE["KELLY"] == "LOCKED_PENDING_VALIDATION"
    assert GOVERNANCE["REAL_ORDERS"] == 0


# ---------------------------------------------------------------- triple barrier
def _real_slice(sym="BTCUSDT", itv="5m", n=300):
    if not REAL_CANDLES.exists():
        pytest.skip("real_candles.json indisponível neste ambiente")
    data = json.loads(REAL_CANDLES.read_text())
    return data["candles"][sym][itv][:n]


def test_triple_barrier_costs_always_deducted():
    rows = _real_slice()
    res = tbs.evaluate_series(rows, "5m")
    for h in res["by_horizon"].values():
        tb = h["triple_barrier"]
        z = tb["zero_cost_reference_only"]["net_ev_return"]
        if z is None:
            continue
        assert tb["maker"]["net_ev_return"] == pytest.approx(z - 0.0004, abs=1e-7)
        assert tb["taker"]["net_ev_return"] == pytest.approx(z - 0.0010, abs=1e-7)
        assert tb["taker"]["net_ev_return"] < tb["maker"]["net_ev_return"] < z


def test_binary_ev_math():
    outs = [{"result": "WIN"}] * 6 + [{"result": "LOSS"}] * 4
    s = tbs.binary_summary(outs, 0.85)
    assert s["hit_rate"] == 0.6
    assert s["ev_per_stake"] == pytest.approx((6 * 0.85 - 4) / 10)


def test_triple_barrier_causality_future_perturbation_real_candles():
    for sym, itv in (("BTCUSDT", "1m"), ("ETHUSDT", "5m"), ("XRPUSDT", "15m")):
        rows = _real_slice(sym, itv, 400)
        assert tbs.future_perturbation_max_diff(rows, itv) == 0.0


def test_triple_barrier_labels_tp_sl_on_real_candles():
    rows = _real_slice("BTCUSDT", "15m", 720)
    res = tbs.evaluate_series(rows, "15m")
    c = res["by_horizon"]["H3"]["triple_barrier"]["taker"]["counts"]
    assert sum(c.values()) == res["by_horizon"]["H3"]["triple_barrier"]["taker"]["n"]
    assert set(c) == {"TP", "SL", "TIMEOUT", "AMBIGUOUS"}


# ---------------------------------------------------------------- API
def test_risk_status_route_auth(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "testpass123")
    monkeypatch.setenv("TITAN_CONNECT", "0")
    monkeypatch.setenv("TITAN_SNIPER_RISK_DB", str(tmp_path / "risk_api.db"))
    app = build_app(Store(tmp_path / "titan.sqlite"))
    with TestClient(app) as client:
        assert client.get("/api/shadow/sniper/risk-status").status_code == 401
        r = client.get("/api/shadow/sniper/risk-status", headers=_auth())
        assert r.status_code == 200
        body = r.json()
        assert body["read_only"] is True
        assert body["DECISION"] == "AGUARDAR"
        assert body["REAL_ORDERS"] == 0
        assert body["cost"] == "R$ 0"
        assert body["MARTINGALE"] == "1.0x_HARD_BLOCKED"
        assert body["deleveraging"]["current_multiplier"] <= 1.0
        assert "vetoed_buckets" in body
        assert set(body["circuit_breakers"]) == {"daily_max_loss", "trailing_drawdown", "loss_streak", "daily_stop_win"}
        assert client.post("/api/shadow/sniper/risk-status", headers=_auth()).status_code == 405
