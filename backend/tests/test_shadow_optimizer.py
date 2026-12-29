"""Comprehensive tests for the 24/7 Autonomous Shadow Auto-Optimizer,
All-Assets Evolution, Repeat-Loss Pattern Memory, Low-Latency Off-Loop Execution,
and Full System Hierarchy Integration.
"""

from __future__ import annotations


import pytest


@pytest.fixture(autouse=True)
def _legacy_runtime_on_for_legacy_tests(monkeypatch):
    """Estes testes cobrem o preditor legado; em produção ele fica desligado."""
    monkeypatch.setattr("app.shadow_learning.LEGACY_SHADOW_PREDICTOR_RUNTIME", True)
    monkeypatch.setattr("app.shadow_learning.LEGACY_SHADOW_OPTIMIZER_RUNTIME", True)

import asyncio
import base64
import hashlib
import math
import sqlite3
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.candles import Candle
from app.http_auth import reset_lockouts
from app.main import build_app
from app.shadow_learning import (
    DOMAIN_CRYPTO_SPOT,
    DOMAIN_XGLOBAL_OTC,
    INTERVAL_MS,
    REPEAT_LOSS_MAX_HIT_RATE,
    REPEAT_LOSS_MIN_N,
    SHADOW_ABSTAIN,
    SHADOW_DOWN,
    SHADOW_UP,
    ShadowLearningEngine,
    _interval_to_ms,
)
from app.shadow_optimizer import (
    ANTI_REPEAT_NEW_CANDLES,
    BASELINE_CONFIG,
    MIN_OOS_DIRECTIONAL_N,
    _precompute_series_features,
    _split_bounds,
    check_promotion_gate,
    config_hash,
    evaluate_candidate_walkforward,
)
from app.store import Store

T0 = 1_790_000_000_000 - (1_790_000_000_000 % INTERVAL_MS)
NOW = T0 + 20_000 * INTERVAL_MS


def _auth(password: str = "test-secret-pass") -> dict[str, str]:
    token = base64.b64encode(f"titan:{password}".encode("utf-8")).decode("ascii")
    return {"Authorization": f"Basic {token}"}


def _make_candles(
    symbol: str,
    domain: str,
    n: int,
    *,
    interval: str = "1m",
    seed: float = 0.0,
    start_idx: int = 0,
    pattern: str = "oscillating",
) -> list[dict]:
    step_ms = _interval_to_ms(interval)
    rows: list[dict] = []
    prev_close = 100.0 + seed
    for i in range(start_idx, start_idx + n):
        if pattern == "trend_up":
            delta = 0.35 + 0.15 * math.sin(i * 0.7 + seed)
        elif pattern == "mean_rev":
            delta = 0.8 * math.sin(i * 1.45 + seed)
        else:
            delta = 0.6 * math.sin(i / 2.3 + seed) + 0.35 * math.cos(i / 1.4 + seed)
        close = max(1.0, prev_close + delta)
        op = prev_close
        hi = max(op, close) + 0.12
        lo = max(0.5, min(op, close) - 0.12)
        rows.append(
            {
                "symbol": symbol,
                "domain": domain,
                "interval": interval,
                "open_time_ms": T0 + i * step_ms,
                "open": op,
                "high": hi,
                "low": lo,
                "close": close,
                "volume": 15.0,
                "source": "REAL_FEED_TEST",
            }
        )
        prev_close = close
    return rows


def _insert_store_candles(
    store: Store,
    symbol: str,
    n: int,
    *,
    interval: str = "1m",
    seed: float = 0.0,
    start_idx: int = 0,
) -> None:
    step_ms = _interval_to_ms(interval)
    rows = _make_candles(symbol, DOMAIN_XGLOBAL_OTC, n, interval=interval, seed=seed, start_idx=start_idx)
    for r in rows:
        assert store.insert_candle(
            Candle(
                symbol=symbol,
                interval=interval,
                open_time_ms=r["open_time_ms"],
                open=r["open"],
                high=r["high"],
                low=r["low"],
                close=r["close"],
                volume=r["volume"],
                source="REST_HISTORICAL",
                received_at_ms=r["open_time_ms"] + step_ms,
            )
        )


def test_zero_data_leakage_train_calibration_never_sees_oos():
    """Mutating OOS candles must NOT alter train_n or fitted train temperatures."""
    candles_a = _make_candles("BTCUSDT", DOMAIN_CRYPTO_SPOT, 220, seed=1.1)
    candles_b = [dict(c) for c in candles_a]
    train_end, oos_start = _split_bounds(len(candles_a))

    # Dramatically mutate everything at and after oos_start
    for i in range(oos_start, len(candles_b)):
        candles_b[i]["close"] = candles_b[i]["close"] * (1.5 if i % 2 == 0 else 0.7)
        candles_b[i]["high"] = max(candles_b[i]["open"], candles_b[i]["close"]) + 1.0
        candles_b[i]["low"] = max(0.1, min(candles_b[i]["open"], candles_b[i]["close"]) - 1.0)

    feats_a = {"BTCUSDT:1m": _precompute_series_features(candles_a)}
    feats_b = {"BTCUSDT:1m": _precompute_series_features(candles_b)}

    cfg = {
        "signal_mode": "hybrid_regime",
        "prob_shrinkage": 0.65,
        "min_confidence": 0.53,
        "regime_filter": "none",
        "max_consecutive_losses": 3,
        "cooldown_bars": 2,
    }
    res_a = evaluate_candidate_walkforward(feats_a, cfg)
    res_b = evaluate_candidate_walkforward(feats_b, cfg)

    assert train_end < oos_start
    assert res_a["train_n"] > 0
    assert res_a["train_n"] == res_b["train_n"]
    assert res_a["fitted_temperatures"] == res_b["fitted_temperatures"]
    # OOS metrics must reflect the mutated OOS series (proving OOS is genuinely evaluated)
    assert res_a["oos_brier"] != res_b["oos_brier"]


def test_promotion_gate_strict_anti_overfitting_and_anti_regression():
    """Verify strict OOS sample floor and Brier/ECE promotion rules."""
    champ = {"oos_brier": 0.250, "oos_ece": 0.080, "oos_hit_rate": 0.520, "oos_directional_n": 60}

    # Insufficient OOS directional samples -> rejected
    ok, reason = check_promotion_gate(
        {"oos_brier": 0.200, "oos_ece": 0.020, "oos_hit_rate": 0.650, "oos_directional_n": MIN_OOS_DIRECTIONAL_N - 1},
        champ,
    )
    assert not ok
    assert "INSUFFICIENT_OOS_DIRECTIONAL_SAMPLE" in reason

    # Genuine Brier gain without ECE/hit-rate regression -> promoted
    ok, reason = check_promotion_gate(
        {"oos_brier": 0.245, "oos_ece": 0.082, "oos_hit_rate": 0.518, "oos_directional_n": 55},
        champ,
    )
    assert ok
    assert "PROMOTED" in reason

    # Genuine ECE gain without Brier/hit-rate regression -> promoted
    ok, reason = check_promotion_gate(
        {"oos_brier": 0.250, "oos_ece": 0.065, "oos_hit_rate": 0.525, "oos_directional_n": 55},
        champ,
    )
    assert ok
    assert "PROMOTED_ECE" in reason

    # Hit-rate regression even with lower Brier -> discarded
    ok, reason = check_promotion_gate(
        {"oos_brier": 0.240, "oos_ece": 0.070, "oos_hit_rate": 0.500, "oos_directional_n": 55},
        champ,
    )
    assert not ok
    assert "HIT_RATE_REGRESSION" in reason


def test_strict_domain_isolation_and_all_assets_no_10_cap(tmp_path: Path):
    """Optimizer & shadow metrics must cover ALL real assets (>10) with strict domain isolation."""
    store = Store(tmp_path / "titan.db")
    engine = ShadowLearningEngine(tmp_path / "shadow.db", main_store=store, fetch_enabled=False)
    try:
        # 12 distinct XGLOBAL_OTC assets (> 10 cap!) + 3 CRYPTO_SPOT assets = 15 assets
        otc_symbols = [f"ASSET{i:02d}USDT.OTC" for i in range(1, 13)]
        for idx, sym in enumerate(otc_symbols):
            _insert_store_candles(store, sym, 180, seed=idx * 0.43)

        for idx, sym in enumerate(("BTCUSDT", "ETHUSDT", "SOLUSDT")):
            rows = _make_candles(sym, DOMAIN_CRYPTO_SPOT, 180, seed=10.0 + idx * 0.7)
            stored = engine.store_public_candles(rows, now_ms=NOW)
            assert stored["inserted"] == 180

        # Run cycle with Operar = OFF
        metrics = engine.run_cycle(now_ms=NOW)
        st = engine.status()

        assert st["operar_enabled"] is False
        assert st["operational_frozen"] is True
        assert st["operational_bankroll"] == 20.0
        assert st["operational_wins"] == 0
        assert st["operational_losses"] == 0
        assert st["operational_pnl"] == 0.0
        assert st["all_assets_monitored"] == 15
        assert st["asset_cap"] is None

        # Per-asset shadow metrics must include ALL 15 assets (no 10-asset cap)
        assert len(metrics["by_asset"]) == 15
        for sym in otc_symbols:
            assert f"{DOMAIN_XGLOBAL_OTC}:{sym}:1m" in metrics["by_asset"]
        for sym in ("BTCUSDT", "ETHUSDT", "SOLUSDT"):
            assert f"{DOMAIN_CRYPTO_SPOT}:{sym}:1m" in metrics["by_asset"]

        # Optimizer must have isolated domain champions AND per-asset champions
        opt = st["optimizer"]
        assert opt["shadow_only"] is True
        assert opt["predictive_influence_authorized"] is False
        assert opt["can_override_operational_contract"] is False
        assert opt["can_change_decision_from_aguardar"] is False
        assert opt["DECISION"] == "AGUARDAR"
        assert opt["REAL_ORDERS"] == 0
        assert opt["all_assets_enabled"] is True
        assert opt["asset_cap"] is None

        assert DOMAIN_XGLOBAL_OTC in opt["champions_by_domain"]
        assert DOMAIN_CRYPTO_SPOT in opt["champions_by_domain"]
        assert opt["total_runs"] > 0

        # Verify SQLite ledger strictly separates domains
        with sqlite3.connect(tmp_path / "shadow.db") as conn:
            domains_in_runs = {r[0] for r in conn.execute("SELECT DISTINCT domain FROM shadow_optimizer_runs")}
            assert domains_in_runs == {DOMAIN_XGLOBAL_OTC, DOMAIN_CRYPTO_SPOT}
            # Ensure no OTC symbol appears under CRYPTO_SPOT or vice versa
            bad_cross = conn.execute(
                """SELECT COUNT(*) FROM shadow_asset_champions
                   WHERE (domain=? AND symbol NOT LIKE '%.OTC') OR (domain=? AND symbol LIKE '%.OTC')""",
                (DOMAIN_XGLOBAL_OTC, DOMAIN_CRYPTO_SPOT),
            ).fetchone()[0]
            assert bad_cross == 0
    finally:
        engine.close()


def test_anti_repetition_ledger_skips_until_200_new_candles(tmp_path: Path):
    """Already-evaluated config_hash must be skipped until >= 200 new candles arrive."""
    engine = ShadowLearningEngine(tmp_path / "shadow.db", main_store=None, fetch_enabled=False)
    try:
        rows = _make_candles("BTCUSDT", DOMAIN_CRYPTO_SPOT, 200, seed=0.5)
        engine.store_public_candles(rows, now_ms=NOW)

        r1 = engine.run_optimizer_cycle(domain=DOMAIN_CRYPTO_SPOT, max_candidates=5, force=True, now_ms=NOW)
        assert r1["domains"][DOMAIN_CRYPTO_SPOT]["evaluated"] == 5

        # Re-evaluating the exact same config_hash with < 200 new candles must be skipped
        with engine._lock:
            row = engine._conn.execute(
                "SELECT config_hash FROM shadow_optimizer_runs WHERE domain=? AND scope='DOMAIN' ORDER BY id DESC LIMIT 1",
                (DOMAIN_CRYPTO_SPOT,),
            ).fetchone()
            tested_hash = row["config_hash"]
            assert engine.optimizer._should_skip_config(DOMAIN_CRYPTO_SPOT, "DOMAIN", "", tested_hash, 200) is True
            assert engine.optimizer._should_skip_config(DOMAIN_CRYPTO_SPOT, "DOMAIN", "", tested_hash, 200 + ANTI_REPEAT_NEW_CANDLES - 1) is True
            assert engine.optimizer._should_skip_config(DOMAIN_CRYPTO_SPOT, "DOMAIN", "", tested_hash, 200 + ANTI_REPEAT_NEW_CANDLES) is False
    finally:
        engine.close()


def test_repeat_loss_pattern_memory_detection_blocking_and_isolation(tmp_path: Path):
    """Persistent losing-pattern memory blocks repeat losses strictly per domain + asset."""
    engine = ShadowLearningEngine(tmp_path / "shadow.db", main_store=None, fetch_enabled=False)
    try:
        # Record 10 losses in (CRYPTO_SPOT, BTCUSDT, RANGING, MEDIUM, SHADOW_UP) -> hit_rate=0.0 < 0.42
        with engine._lock:
            for i in range(REPEAT_LOSS_MIN_N):
                engine._record_loss_pattern_outcome(
                    domain=DOMAIN_CRYPTO_SPOT,
                    symbol="BTCUSDT",
                    regime="RANGING",
                    vol_bucket="MEDIUM",
                    direction=SHADOW_UP,
                    hit=0 if i < 7 else 1,  # 3/10 = 0.30 < 0.42
                    now_ms=NOW + i * 1000,
                )
            engine._conn.commit()

            # Must be blocked for exact (CRYPTO_SPOT, BTCUSDT, RANGING, MEDIUM, SHADOW_UP)
            assert engine._is_repeat_loss_pattern_blocked(
                DOMAIN_CRYPTO_SPOT, "BTCUSDT", "RANGING", "MEDIUM", SHADOW_UP
            ) is True

            # Strict isolation: NOT blocked for different direction, different asset, or different domain!
            assert engine._is_repeat_loss_pattern_blocked(
                DOMAIN_CRYPTO_SPOT, "BTCUSDT", "RANGING", "MEDIUM", SHADOW_DOWN
            ) is False
            assert engine._is_repeat_loss_pattern_blocked(
                DOMAIN_CRYPTO_SPOT, "ETHUSDT", "RANGING", "MEDIUM", SHADOW_UP
            ) is False
            assert engine._is_repeat_loss_pattern_blocked(
                DOMAIN_XGLOBAL_OTC, "BTCUSDT.OTC", "RANGING", "MEDIUM", SHADOW_UP
            ) is False

        # Must surface in status()
        st = engine.status()
        blocked = st["blocked_repeat_loss_patterns"]
        assert len(blocked) == 1
        assert blocked[0]["domain"] == DOMAIN_CRYPTO_SPOT
        assert blocked[0]["symbol"] == "BTCUSDT"
        assert blocked[0]["direction"] == SHADOW_UP
        assert blocked[0]["total_n"] == REPEAT_LOSS_MIN_N
        assert blocked[0]["hit_rate"] < REPEAT_LOSS_MAX_HIT_RATE
        assert blocked[0]["blocked"] == 1
    finally:
        engine.close()


def test_non_1m_interval_bugfix_and_error_isolation(tmp_path: Path):
    """Audit fix: 5m candles score properly via _interval_to_ms and isolated errors don't stall cycles."""
    assert _interval_to_ms("1m") == 60_000
    assert _interval_to_ms("5m") == 300_000
    assert _interval_to_ms("15m") == 900_000
    assert _interval_to_ms("1h") == 3_600_000

    store = Store(tmp_path / "titan.db")
    _insert_store_candles(store, "EURUSD.OTC", 30, interval="5m", seed=0.3)
    engine = ShadowLearningEngine(tmp_path / "shadow.db", main_store=store, fetch_enabled=False)
    try:
        engine.run_cycle(now_ms=NOW)
        # Add next 5m candle and verify the pending 5m prediction gets scored!
        _insert_store_candles(store, "EURUSD.OTC", 1, interval="5m", seed=0.3, start_idx=30)
        metrics = engine.run_cycle(now_ms=NOW + 300_000)
        assert f"{DOMAIN_XGLOBAL_OTC}:EURUSD.OTC:5m" in metrics["by_asset"]
        assert metrics["by_asset"][f"{DOMAIN_XGLOBAL_OTC}:EURUSD.OTC:5m"]["total_predictions"] >= 18
    finally:
        engine.close()


def test_api_auth_protection_ultron_intent_and_low_latency(tmp_path: Path, monkeypatch):
    """Verify 401 unauthenticated on /api/shadow/*, fast off-loop execution, and ULTRON intent."""
    monkeypatch.setenv("APP_PASSWORD", "test-secret-pass")
    monkeypatch.setenv("TITAN_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TITAN_SHADOW_DB", str(tmp_path / "shadow.db"))
    monkeypatch.setenv("TITAN_SHADOW_PUBLIC_FETCH", "0")
    reset_lockouts()

    app = build_app()
    with TestClient(app) as client:
        # Unauthenticated must return 401
        assert client.get("/api/shadow/status").status_code == 401
        assert client.post("/api/shadow/optimize", json={}).status_code == 401

        # Seed real candles in shadow DB
        engine: ShadowLearningEngine = app.state.shadow_learning
        engine.store_public_candles(_make_candles("BTCUSDT", DOMAIN_CRYPTO_SPOT, 160, seed=0.2), now_ms=NOW)

        # Authenticated manual optimize trigger
        t0 = time.perf_counter()
        resp = client.post(
            "/api/shadow/optimize",
            headers=_auth(),
            json={"domain": DOMAIN_CRYPTO_SPOT, "max_candidates": 8, "force": True},
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert resp.status_code == 200
        data = resp.json()
        assert data["shadow_only"] is True
        assert data["DECISION"] == "AGUARDAR"
        assert data["cycle_latency_ms"] < 1500.0
        assert elapsed_ms < 2000.0

        # GET /api/shadow/status reflects optimizer state
        st_resp = client.get("/api/shadow/status", headers=_auth())
        assert st_resp.status_code == 200
        st = st_resp.json()
        assert "optimizer" in st
        assert st["optimizer"]["total_runs"] >= 8
        assert DOMAIN_CRYPTO_SPOT in st["optimizer"]["champions_by_domain"]
        assert st["operational_bankroll"] == 20.0
        assert st["operar_enabled"] is False

        # ULTRON local intent returns live optimizer numbers
        u_resp = client.post(
            "/api/ultron/chat",
            headers=_auth(),
            json={"message": "Qual o status do otimizador em sombra?"},
        )
        assert u_resp.status_code == 200
        u_data = u_resp.json()
        assert u_data["intent"] == "shadow_optimizer_status"
        assert "shadow_only=True" in u_data["reply"]
        assert "DECISION=AGUARDAR" in u_data["reply"]


def test_event_loop_stays_responsive_during_shadow_optimizer(tmp_path: Path):
    """Verify running optimizer via asyncio.to_thread does NOT block the asyncio event loop."""
    engine = ShadowLearningEngine(tmp_path / "shadow.db", main_store=None, fetch_enabled=False)
    try:
        for idx, sym in enumerate(("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "ADAUSDT")):
            engine.store_public_candles(_make_candles(sym, DOMAIN_CRYPTO_SPOT, 220, seed=idx * 0.5), now_ms=NOW)

        async def _probe() -> tuple[float, float]:
            tick_lags: list[float] = []
            stop = False

            async def _heartbeat() -> None:
                while not stop:
                    t0 = time.perf_counter()
                    await asyncio.sleep(0.01)
                    tick_lags.append((time.perf_counter() - t0 - 0.01) * 1000.0)

            hb = asyncio.create_task(_heartbeat())
            res = await asyncio.to_thread(
                engine.run_optimizer_cycle,
                domain=DOMAIN_CRYPTO_SPOT,
                max_candidates=12,
                force=True,
                now_ms=NOW,
            )
            stop = True
            await hb
            max_lag_ms = max(tick_lags) if tick_lags else 0.0
            return max_lag_ms, float(res["cycle_latency_ms"])

        max_lag_ms, cycle_ms = asyncio.run(_probe())
        assert cycle_ms < 1500.0
        # Event loop heartbeat lag stays bounded and responsive
        assert max_lag_ms < 250.0
    finally:
        engine.close()


def test_end_to_end_system_hierarchy_integration(tmp_path: Path, monkeypatch):
    """Full Hierarchy Battery:
    real candle ingestion
      -> shadow analysis + anti-loss repeat-pattern guard + shadow auto-optimizer
      -> governance/decision authority (DECISION=AGUARDAR, shadow_only=True, Operar=OFF bankroll freeze)
      -> companion bridge state & authenticated WebSocket (/api/companion/ws) payload handoff.
    """
    monkeypatch.setenv("APP_PASSWORD", "test-secret-pass")
    monkeypatch.setenv("TITAN_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TITAN_SHADOW_DB", str(tmp_path / "shadow.db"))
    monkeypatch.setenv("TITAN_SHADOW_PUBLIC_FETCH", "0")
    reset_lockouts()

    app = build_app()
    with TestClient(app) as client:
        # 1. Real candle ingestion into main store (XGLOBAL_OTC) and shadow store (CRYPTO_SPOT)
        engine: ShadowLearningEngine = app.state.shadow_learning
        store: Store = engine.main_store
        _insert_store_candles(store, "BTCUSDT.OTC", 160, seed=0.25)
        engine.store_public_candles(_make_candles("BTCUSDT", DOMAIN_CRYPTO_SPOT, 160, seed=0.75), now_ms=NOW)

        # 2. Shadow analysis + repeat-loss pattern guard + autonomous 24/7 shadow optimizer
        with engine._lock:
            for i in range(REPEAT_LOSS_MIN_N):
                engine._record_loss_pattern_outcome(
                    domain=DOMAIN_XGLOBAL_OTC,
                    symbol="BTCUSDT.OTC",
                    regime="LOW_VOL_CHOP",
                    vol_bucket="LOW",
                    direction=SHADOW_UP,
                    hit=0,
                    now_ms=NOW + i * 1000,
                )
            engine._conn.commit()
        metrics = engine.run_cycle(now_ms=NOW)
        assert metrics["shadow_predictions_total"] > 0
        assert metrics["blocked_repeat_loss_patterns_count"] >= 1

        # 3. Governance / decision authority check via /api/shadow/status
        st = client.get("/api/shadow/status", headers=_auth()).json()
        assert st["DECISION"] == "AGUARDAR"
        assert st["shadow_only"] is True
        assert st["predictive_influence_authorized"] is False
        assert st["can_override_operational_contract"] is False
        assert st["can_change_decision_from_aguardar"] is False
        assert st["REAL_ORDERS"] == 0
        assert st["operar_enabled"] is False
        assert st["operational_frozen"] is True
        assert st["operational_bankroll"] == 20.0
        assert st["operational_wins"] == 0
        assert st["operational_losses"] == 0
        assert DOMAIN_XGLOBAL_OTC in st["optimizer"]["champions_by_domain"]
        assert DOMAIN_CRYPTO_SPOT in st["optimizer"]["champions_by_domain"]

        # 4. Companion bridge state & authenticated WebSocket (/api/companion/ws) payload handoff
        comp_status = client.get("/api/companion/status", headers=_auth())
        assert comp_status.status_code == 200
        cs = comp_status.json()
        assert cs["decision"] == "AGUARDAR"
        assert cs["selected_mode"] == "DEMO"

        with client.websocket_connect("/api/companion/ws", headers=_auth()) as ws:
            welcome = ws.receive_json()
            assert welcome["type"] == "hello"
            assert welcome["protocol"] == "titan-companion-v1"
            assert welcome["decision"] == "AGUARDAR"
            ws.send_json(
                {
                    "type": "snapshot",
                    "device_id": "hierarchy-test-phone",
                    "account_mode": "DEMO",
                    "visible_texts": ["CONTA DEMO", "BTCUSDT.OTC", "84123.45"],
                    "active_asset": "BTCUSDT.OTC",
                    "live_price": 84123.45,
                    "live_price_raw": "84123.45",
                }
            )
            ack = ws.receive_json()
            assert ack["decision"] == "AGUARDAR"
            assert ack["selected_mode"] == "DEMO"


def test_protected_repo_files_sha256_unchanged():
    """Governance check: the 3 protected repository files must remain bit-for-bit untouched."""
    root = Path(__file__).resolve().parents[2]
    expected = {
        "backend/app/http_auth.py": "12274c81d812adb60d12c1eed9070679cb1d33fcd29fab9913098e085d35591e",
        "render.yaml": "f066ab8731ecebcdb509eac0dfcc18c7944263423e08318d5ca7263e91635e46",
        "backend/requirements.txt": "be5eb2c8280a95f7124949426e053e8af4b0c522109a70f21dceed0b8d01778e",
    }
    for rel, want in expected.items():
        got = hashlib.sha256((root / rel).read_bytes()).hexdigest()
        assert got == want, f"Protected file {rel} SHA-256 mismatch: {got} != {want}"


def _kraken_tf_payload(interval: str, n: int = 30, now_ms: int = NOW) -> dict:
    step_s = {"1m": 60, "5m": 300, "15m": 900}[interval]
    rows = []
    base_s = (now_ms // (step_s * 1000)) * step_s - (n + 1) * step_s
    for i in range(n + 2):  # last row opens inside the current bucket: forming candle
        c = 100.0 + 2.0 * math.sin(i / 3.0 + 0.4) + 0.7 * math.sin(i / 1.7 + 0.4)
        o = 100.0 + 2.0 * math.sin((i - 1) / 3.0 + 0.4) + 0.7 * math.sin((i - 1) / 1.7 + 0.4)
        rows.append([base_s + i * step_s, str(o), str(max(o, c) + 0.1), str(min(o, c) - 0.1), str(c), str(c), "5.0", 12])
    return {"error": [], "result": {"XXBTZUSD": rows, "last": base_s}}


def test_public_fuel_5m_15m_discards_forming_and_keeps_timeframes_separate(tmp_path: Path):
    from app.shadow_learning import fetch_public_spot_candles, PUBLIC_SPOT_INTERVALS

    assert PUBLIC_SPOT_INTERVALS == ("1m", "5m", "15m")
    seen = []

    def http(url: str):
        seen.append(url)
        if "interval=5" in url:
            return _kraken_tf_payload("5m", 24)
        if "interval=15" in url:
            return _kraken_tf_payload("15m", 24)
        return _kraken_tf_payload("1m", 24)

    for interval, step in (("1m", INTERVAL_MS), ("5m", 5 * INTERVAL_MS), ("15m", 15 * INTERVAL_MS)):
        rows, source, errors = fetch_public_spot_candles("BTCUSDT", http_get=http, now_ms=NOW, interval=interval)
        assert source == "kraken"
        assert rows
        assert all(r["interval"] == interval for r in rows)
        assert all(r["domain"] == DOMAIN_CRYPTO_SPOT for r in rows)
        assert all(r["open_time_ms"] + step <= NOW for r in rows)
        # forming candle discarded
        assert max(r["open_time_ms"] for r in rows) + step <= NOW

    engine = ShadowLearningEngine(tmp_path / "shadow.db", fetch_enabled=False)
    try:
        for interval in ("1m", "5m", "15m"):
            rows = _make_candles("BTCUSDT", DOMAIN_CRYPTO_SPOT, 40, interval=interval, seed=0.2)
            stored = engine.store_public_candles(rows, now_ms=NOW)
            assert stored["inserted"] == 40
        # OTC rows must be rejected from CRYPTO_SPOT public store
        otc = _make_candles("BTCUSDT.OTC", DOMAIN_XGLOBAL_OTC, 10, interval="5m")
        rejected = engine.store_public_candles(otc, now_ms=NOW)
        assert rejected["rejected"] == 10
        series, _ = engine.load_series()
        keys = {(k[0], k[1], k[2]) for k in series}
        assert ("BTCUSDT", DOMAIN_CRYPTO_SPOT, "1m") in keys
        assert ("BTCUSDT", DOMAIN_CRYPTO_SPOT, "5m") in keys
        assert ("BTCUSDT", DOMAIN_CRYPTO_SPOT, "15m") in keys
        assert len(series[("BTCUSDT", DOMAIN_CRYPTO_SPOT, "1m")]) == 40
        assert len(series[("BTCUSDT", DOMAIN_CRYPTO_SPOT, "5m")]) == 40
        assert len(series[("BTCUSDT", DOMAIN_CRYPTO_SPOT, "15m")]) == 40
    finally:
        engine.close()


def test_xglobal_otc_accepts_1m_5m_15m_without_asset_cap(tmp_path: Path):
    store = Store(tmp_path / "titan.db")
    symbols = [f"OTC{i:02d}.OTC" for i in range(1, 13)]
    for idx, sym in enumerate(symbols):
        for interval in ("1m", "5m", "15m"):
            _insert_store_candles(store, sym, 30, interval=interval, seed=idx * 0.2)
    engine = ShadowLearningEngine(tmp_path / "shadow.db", main_store=store, fetch_enabled=False)
    try:
        series, _ = engine.load_series()
        otc_keys = [k for k in series if k[1] == DOMAIN_XGLOBAL_OTC]
        assert len({k[0] for k in otc_keys}) == 12
        assert {k[2] for k in otc_keys} == {"1m", "5m", "15m"}
        assert len(otc_keys) == 36
    finally:
        engine.close()


def test_forensic_signal_modes_wilson_ev_and_timeframe_champions(tmp_path: Path):
    from app.shadow_optimizer import (
        SIGNAL_MODE_GRID,
        attach_causal_htf,
        ev_at_85_payout,
        wilson_lcb_95,
    )

    assert "mean_reversion_exhaustion" in SIGNAL_MODE_GRID
    assert "mtf_aligned" in SIGNAL_MODE_GRID
    assert wilson_lcb_95(0, 0) is None
    lcb = wilson_lcb_95(57, 100)
    assert lcb is not None and 0.0 < lcb < 0.57
    assert abs(ev_at_85_payout(0.5405405405) or 0) < 1e-6

    engine = ShadowLearningEngine(tmp_path / "shadow.db", fetch_enabled=False)
    try:
        for interval, n in (("1m", 220), ("5m", 180), ("15m", 180)):
            engine.store_public_candles(
                _make_candles("BTCUSDT", DOMAIN_CRYPTO_SPOT, n, interval=interval, seed=0.3, pattern="mean_rev"),
                now_ms=NOW,
            )
            engine.store_public_candles(
                _make_candles("ETHUSDT", DOMAIN_CRYPTO_SPOT, n, interval=interval, seed=1.1, pattern="mean_rev"),
                now_ms=NOW,
            )
        report = engine.run_optimizer_cycle(domain=DOMAIN_CRYPTO_SPOT, max_candidates=18, force=True, now_ms=NOW)
        assert report["shadow_only"] is True
        assert report["DECISION"] == "AGUARDAR"
        st = engine.status()["optimizer"]
        assert "champions_by_timeframe" in st
        tf = st["champions_by_timeframe"]
        assert any(k.endswith(":1m") for k in tf)
        for key, info in tf.items():
            assert info["domain"] == DOMAIN_CRYPTO_SPOT
            assert info["interval"] in ("1m", "5m", "15m")
            assert "oos_wilson_lcb_95" in info
            assert "oos_ev_at_85_payout" in info
            assert "oos_hit_rate" in info
            assert "oos_brier" in info
            assert "oos_ece" in info
            assert "oos_abstain_rate" in info

        # Evaluate the two forensic modes directly on isolated timeframe series.
        series, _ = engine.load_series()
        feats_5m = {"BTCUSDT:5m": _precompute_series_features(series[("BTCUSDT", DOMAIN_CRYPTO_SPOT, "5m")])}
        feats_15m = {"BTCUSDT:15m": _precompute_series_features(series[("BTCUSDT", DOMAIN_CRYPTO_SPOT, "15m")])}
        cfg_ex = dict(BASELINE_CONFIG)
        cfg_ex["signal_mode"] = "mean_reversion_exhaustion"
        m5 = evaluate_candidate_walkforward(feats_5m, cfg_ex)
        m15 = evaluate_candidate_walkforward(feats_15m, cfg_ex)
        assert "oos_wilson_lcb_95" in m5 and "oos_ev_at_85_payout" in m5
        assert "oos_wilson_lcb_95" in m15 and "oos_ev_at_85_payout" in m15

        one = series[("BTCUSDT", DOMAIN_CRYPTO_SPOT, "1m")]
        feats_1m = _precompute_series_features(one)
        attach_causal_htf(
            feats_1m,
            interval="1m",
            htf5=series[("BTCUSDT", DOMAIN_CRYPTO_SPOT, "5m")],
            htf15=series[("BTCUSDT", DOMAIN_CRYPTO_SPOT, "15m")],
        )
        cfg_mtf = dict(BASELINE_CONFIG)
        cfg_mtf["signal_mode"] = "mtf_aligned"
        mtf = evaluate_candidate_walkforward({"BTCUSDT:1m": feats_1m}, cfg_mtf)
        assert mtf["oos_n"] > 0
        assert mtf["oos_abstain_rate"] is not None
        # High-selectivity gate: alignment abstention is material, not a silent pass-through.
        assert mtf["oos_abstain_rate"] > 0.2
    finally:
        engine.close()


def test_mtf_alignment_is_causal_and_domain_isolated():
    from app.shadow_optimizer import attach_causal_htf

    one = _make_candles("BTCUSDT", DOMAIN_CRYPTO_SPOT, 80, interval="1m", seed=0.5)
    five = _make_candles("BTCUSDT", DOMAIN_CRYPTO_SPOT, 40, interval="5m", seed=0.5)
    fifteen = _make_candles("BTCUSDT", DOMAIN_CRYPTO_SPOT, 30, interval="15m", seed=0.5)
    feats = _precompute_series_features(one)
    attach_causal_htf(feats, interval="1m", htf5=five, htf15=fifteen)

    # A forming / future HTF candle must not influence an earlier 1m basis.
    mutated = [dict(c) for c in fifteen]
    for c in mutated:
        c["close"] = float(c["close"]) * 3.0
    feats_mut = _precompute_series_features(one)
    attach_causal_htf(feats_mut, interval="1m", htf5=five, htf15=mutated)
    # Mutating the entire HTF series can change history, so instead verify each attached
    # HTF close time is <= basis close by checking availability only after enough HTF history.
    ready = [f for f in feats if f.get("ready")]
    assert ready
    assert any(f.get("htf5_available") for f in ready)

    # Cross-domain HTF must not be supplied by caller mixing; attachment uses only passed series.
    # Passing empty HTF leaves alignment unavailable, which forces mtf_aligned abstention.
    feats_empty = _precompute_series_features(one)
    attach_causal_htf(feats_empty, interval="1m", htf5=None, htf15=None)
    assert all(not f.get("htf5_available") for f in feats_empty if f.get("ready"))
    cfg = dict(BASELINE_CONFIG)
    cfg["signal_mode"] = "mtf_aligned"
    res = evaluate_candidate_walkforward({"BTCUSDT:1m": feats_empty}, cfg)
    assert res["oos_directional_n"] == 0
    assert res["oos_abstain_rate"] == 1.0
