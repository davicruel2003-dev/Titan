import base64
import os

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.experimental import ExperimentalLedger
from app.features import causal_matrix, vertical_labels
from app.main import build_app
from app.paper import PaperEngine
from app.probability import (
    calibrated_at,
    expected_value,
    monte_carlo,
    suggest,
    suggestion_record_by_fold,
    with_suggestion,
)
from app.safety import (
    EXTERNAL_FALLBACKS_DISABLED,
    KELLY,
    LIVE_EXECUTION,
    MARTINGALE,
    PAPER_ONLY,
    REAL_ORDERS,
    SHADOW_ONLY,
    SYNTHETIC_DATA,
    XGLOBAL_ONLY,
)
from app.store import Store


def _xy(n=360, seed=3):
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, n)))
    open_ = np.concatenate([[close[0]], close[:-1]])
    high = np.maximum(open_, close) * 1.002
    low = np.minimum(open_, close) * 0.998
    volume = np.full(n, 5.0)
    times = np.arange(n, dtype=np.int64) * 60_000 + 1_700_000_000_000
    matrix = causal_matrix(times, open_, high, low, close, volume)
    from app.probability import FEATURE_INDEX

    return matrix[:, list(FEATURE_INDEX)], vertical_labels(close, 1)


def test_calibration_ignores_the_future():
    X, y = _xy()
    before = calibrated_at(X, y, 240, "platt")
    changed_x = X.copy()
    changed_x[250:] = 0
    changed_y = y.copy()
    changed_y[250:] = 1
    after = calibrated_at(changed_x, changed_y, 240, "platt")
    assert before == after
    assert 0.0 <= before <= 1.0


def test_suggestion_is_not_the_certified_signal():
    strong = suggest(0.70, 0.55, 0.80)
    assert strong["suggestion"] == "COMPRA"
    assert strong["certified"] is False
    shown = with_suggestion({"p_up": 0.70, "threshold": 0.55, "holdout_suggestions": {"n": 40, "hits": 22, "hit_rate": 0.55, "wilson95": [0.4, 0.7]}, "band": {"n": 0}}, 0.80)
    assert shown["suggestion"] == "COMPRA"
    assert shown["certified_signal"] == "AGUARDAR"
    assert shown["certified"] is False
    weak = suggest(0.53, 0.55, 0.80)
    assert weak["suggestion"] == "AGUARDAR"
    blocked = suggest(0.552, 0.52, 0.80)
    assert blocked["suggestion"] == "AGUARDAR"
    assert "break-even" in blocked["reason"]
    assert expected_value(0.5, 0.8) == pytest.approx(-0.1)


def test_experimental_ledger_is_separate(tmp_path):
    store = Store(tmp_path / "sep.db")
    paper = PaperEngine(store)
    ledger = ExperimentalLedger(store)
    before = store.account()["balance"]
    opened = ledger.try_open(
        symbol="BTCUSDT.OTC",
        direction="COMPRA",
        now_ms=1_000,
        horizon=1,
        entry_close=10,
        interval="1m",
        payout_profit_fraction=0.8,
    )
    assert opened["opened"] is True
    assert store.account()["balance"] == before
    assert store.experimental_account()["balance"] == 20
    ledger.settle(store.open_experimental()[0], 9, 2_000)
    assert store.account()["balance"] == before
    assert store.experimental_account()["balance"] < 20
    assert store.experimental_account()["stake"] == 0.40
    paper_state = paper.state([], [], {}, None)
    assert paper_state["account"]["balance"] == before


def test_monte_carlo_is_deterministic():
    a = monte_carlo(0.55, 0.8, n_paths=40, max_steps=25, seed=7)
    b = monte_carlo(0.55, 0.8, n_paths=40, max_steps=25, seed=7)
    c = monte_carlo(0.55, 0.8, n_paths=40, max_steps=25, seed=8)
    assert a == b
    assert a["p_reach_1000"] != c["p_reach_1000"] or a["p_ruin"] != c["p_ruin"] or a["seed"] != c["seed"]
    assert 0.0 <= a["p_reach_120"] <= 1.0
    assert a["stake"] == 0.4
    assert "HIPOTÉTICO" in a["payout_label"]


def test_safety_controls_are_unchanged_and_public_api_is_closed(tmp_path):
    assert PAPER_ONLY == "ACTIVE"
    assert XGLOBAL_ONLY == "ACTIVE"
    assert SHADOW_ONLY is True
    assert REAL_ORDERS == 0
    assert LIVE_EXECUTION == "DISABLED"
    assert EXTERNAL_FALLBACKS_DISABLED is True
    assert SYNTHETIC_DATA == "PROHIBITED"
    assert MARTINGALE == "1.0x_HARD_BLOCKED"
    assert KELLY == "LOCKED_PENDING_80PCT_CERTIFICATION"
    app = build_app(Store(tmp_path / "api.db"))
    token = base64.b64encode(f"titan:{os.environ['APP_PASSWORD']}".encode()).decode()
    with TestClient(app, headers={"Authorization": f"Basic {token}"}) as client:
        assert client.post("/api/models/rollback", json={"version": "v0001"}).status_code == 403
        paths = client.get("/openapi.json").json()["paths"]
        for path in paths:
            assert "shell" not in path
            assert "exec" not in path
        page = client.get("/").text
        assert "localhost" not in page
        script = client.get("/static/app.js").text
        assert "localhost" not in script
        assert "window.location" in script
        assert 'protocol === "https:"' in script


def test_walkforward_metrics_keep_each_fold_threshold():
    blocks = [
        (np.array([0.60, 0.40]), np.array([1.0, 0.0]), 0.55),
        (np.array([0.60, 0.40]), np.array([1.0, 0.0]), 0.65),
    ]
    result = suggestion_record_by_fold(blocks)
    # O primeiro fold gera duas operações corretas; no segundo, tau=0.65
    # corretamente impede operações. Aplicar o último tau a todo o passado
    # apagaria indevidamente os dois resultados do primeiro fold.
    assert result["n"] == 2
    assert result["hits"] == 2
    assert result["hit_rate"] == 1.0
    assert result["thresholds_by_fold"] == [0.55, 0.65]
    assert result["threshold_policy"].startswith("limiar selecionado")



def test_time_gaps_reset_features_and_invalidate_horizon_labels():
    from app.features import NAMES

    base = 1_700_000_000_000
    times = np.concatenate([
        base + np.arange(30, dtype=np.int64) * 60_000,
        base + (40 + np.arange(25, dtype=np.int64)) * 60_000,
    ])
    close = np.linspace(100.0, 110.0, len(times))
    open_ = np.concatenate(([close[0]], close[:-1]))
    high = np.maximum(open_, close) * 1.001
    low = np.minimum(open_, close) * 0.999
    volume = np.full(len(times), 5.0)
    matrix = causal_matrix(times, open_, high, low, close, volume, bar_ms=60_000)
    ret20 = matrix[:, NAMES.index("ret_20")]
    labels = vertical_labels(close, 1, times=times, bar_ms=60_000)
    assert np.isnan(ret20[30:50]).all()
    assert np.isfinite(ret20[50])
    assert np.isfinite(labels[28])
    assert np.isnan(labels[29])
    assert np.isfinite(labels[30])


def test_research_data_audit_rejects_bad_ohlcv_and_counts_missing_bars(tmp_path, monkeypatch):
    from app.safety import ASSETS
    from research import run_probabilities

    monkeypatch.setattr(run_probabilities, "MIN_CANDLES_PER_ASSET", 2)
    monkeypatch.setattr(run_probabilities, "MAX_MISSING_1M_BARS", 2)
    payload = {}
    for symbol in ASSETS:
        payload[f"{symbol}_t"] = np.array([0, 60_000, 180_000], dtype=np.int64)
        payload[f"{symbol}_o"] = np.array([100.0, 101.0, 102.0])
        payload[f"{symbol}_h"] = np.array([101.0, 102.0, 103.0])
        payload[f"{symbol}_l"] = np.array([99.0, 100.0, 101.0])
        payload[f"{symbol}_c"] = np.array([100.5, 101.5, 102.5])
        payload[f"{symbol}_v"] = np.array([1.0, 1.0, 1.0])
    # Uma lacuna simples é contabilizada, não preenchida artificialmente.
    payload[f"{ASSETS[0]}_t"] = np.array([0, 60_000, 600_000], dtype=np.int64)
    # Candle inválido e timestamps fora de ordem devem bloquear o treino.
    payload[f"{ASSETS[1]}_h"][1] = 90.0
    payload[f"{ASSETS[2]}_t"] = np.array([0, 120_000, 60_000], dtype=np.int64)
    path = tmp_path / "m1.npz"
    np.savez_compressed(path, **payload)
    audit = run_probabilities.audit_npz(path)
    assert audit["symbols"][ASSETS[0]]["missing_1m_bars"] == 8
    assert audit["symbols"][ASSETS[1]]["invalid_ohlc"] == 1
    assert audit["symbols"][ASSETS[2]]["non_monotonic_steps"] == 1
    errors = run_probabilities.data_quality_errors(audit)
    assert any(ASSETS[0] in error and "lacunas" in error for error in errors)
    assert any(ASSETS[1] in error and "OHLCV" in error for error in errors)
    assert any(ASSETS[2] in error and "fora de ordem" in error for error in errors)
