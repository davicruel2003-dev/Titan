"""Testes de operação paper liberada com probabilidades reais e modos 3 ativos / 10 ativos."""

from __future__ import annotations

from pathlib import Path

import base64
import os

import numpy as np
from fastapi.testclient import TestClient

from app.auto_paper import (
    FIXED_STAKE,
    PORTFOLIO_MODE_3,
    PORTFOLIO_MODE_10,
    AutoPaper,
    bankroll_asset_cap,
    max_assets_for_mode,
)
from app.candles import Candle
from app.engine import decide
from app.main import build_app
from app.safety import ASSETS, LIVE_EXECUTION, MARTINGALE, REAL_ORDERS
from app.service import Hub
from app.store import Store


def _auth_headers() -> dict[str, str]:
    token = base64.b64encode(f"titan:{os.environ['APP_PASSWORD']}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def _seed_trend(store: Store, symbol: str, n: int = 80, step: float = 0.35) -> None:
    start = 1_700_000_000_000 - (1_700_000_000_000 % 300_000)
    for i in range(n):
        close = 100.0 + i * step
        store.insert_candle(
            Candle(
                symbol=symbol,
                interval="1m",
                open_time_ms=start + i * 60_000,
                open=close - abs(step) * 0.4,
                high=close + abs(step) * 0.6,
                low=close - abs(step) * 0.6,
                close=close,
                volume=1.0,
                source="REST_HISTORICAL",
                received_at_ms=start + (i + 1) * 60_000,
            )
        )


def test_unlocked_paper_decision_uses_real_probabilities_and_respects_market_closed():
    n = 80
    close = 100.0 + np.arange(n, dtype=float) * 0.5
    open_ = close - 0.2
    high = close + 0.3
    low = close - 0.3
    uncertified_spec = {
        "approved": False,
        "reason": "nenhuma configuração passou na validação de desenvolvimento",
        "weights": {},
        "tau": 1.0,
        "timeframe": "5m",
        "horizon": 1,
    }
    locked = decide("BTCUSDT.OTC", open_, high, low, close, uncertified_spec, 0.95, allow_unlocked_paper=False)
    assert locked["signal"] == "AGUARDAR"
    assert "validação de desenvolvimento" in locked["justification"]

    unlocked = decide("BTCUSDT.OTC", open_, high, low, close, uncertified_spec, 0.95, allow_unlocked_paper=True)
    assert unlocked["unlocked_paper_mode"] is True
    assert 0.0 <= unlocked["p_up"] <= 1.0
    assert abs((unlocked["p_up"] + unlocked["p_down"]) - 1.0) < 1e-9
    assert unlocked["p_up"] != 0.5
    assert unlocked["consensus"] > 0.0
    assert unlocked["confidence"] > 0.0
    assert "Modo Operação Liberada" in unlocked["justification"]
    assert "validação de desenvolvimento" not in unlocked["justification"]

    closed = decide(
        "BTCUSDT.OTC",
        open_,
        high,
        low,
        close,
        uncertified_spec,
        0.95,
        allow_unlocked_paper=True,
        market_closed=True,
    )
    assert closed["signal"] == "AGUARDAR"
    assert "mercado fechado" in closed["justification"]


def test_bankroll_and_portfolio_mode_caps():
    assert bankroll_asset_cap(0.50) == 0
    assert bankroll_asset_cap(1.00) == 1
    assert bankroll_asset_cap(5.00) == 1
    assert bankroll_asset_cap(10.00) == 2
    assert bankroll_asset_cap(20.00) == 4
    assert bankroll_asset_cap(35.00) == 7
    assert bankroll_asset_cap(50.00) == 10
    assert bankroll_asset_cap(1000.00) == 10

    assert max_assets_for_mode(PORTFOLIO_MODE_3, 20.00) == 3
    assert max_assets_for_mode(PORTFOLIO_MODE_3, 1000.00) == 3
    assert max_assets_for_mode(PORTFOLIO_MODE_3, 0.50) == 0
    assert max_assets_for_mode(PORTFOLIO_MODE_10, 20.00) == 4
    assert max_assets_for_mode(PORTFOLIO_MODE_10, 35.00) == 7
    assert max_assets_for_mode(PORTFOLIO_MODE_10, 1000.00) == 10


def test_auto_paper_enforces_3_ativos_and_10_ativos_and_market_closed(tmp_path):
    store = Store(tmp_path / "caps.db")
    auto = AutoPaper(store)
    assert auto.state()["enabled"] is False
    auto.set_enabled(True)
    # Banca alta ($1000): modo 3_ATIVOS trava em 3 ativos
    account = store.auto_account()
    account["balance"] = 1000.0
    account["peak"] = 1000.0
    store.save_auto_account(account)

    auto.set_portfolio_mode(PORTFOLIO_MODE_3)
    assert auto.state()["max_assets_allowed"] == 3

    # market_closed=True é sempre bloqueado
    closed_res = auto.on_candle(
        symbol=ASSETS[0],
        certified_signal="AGUARDAR",
        certified=False,
        suggestion="COMPRA",
        fresh=True,
        source="LIVE_WS",
        entry_close=100.0,
        now_ms=1_700_000_000_000,
        market_closed=True,
    )
    assert closed_res["opened"]["opened"] is False
    assert "mercado fechado" in closed_res["opened"]["reason"]

    opened_count = 0
    for idx, sym in enumerate(ASSETS[:5]):
        res = auto.on_candle(
            symbol=sym,
            certified_signal="AGUARDAR",
            certified=False,
            suggestion="COMPRA",
            fresh=True,
            source="LIVE_WS",
            entry_close=100.0 + idx,
            now_ms=1_700_000_000_000,
        )
        if res["opened"]["opened"]:
            opened_count += 1
    assert opened_count == 3
    assert len(store.open_auto_trades()) == 3

    # Mudar para 10_ATIVOS com banca $1000 libera até 10 ativos
    auto.set_portfolio_mode(PORTFOLIO_MODE_10)
    assert auto.state()["max_assets_allowed"] == 10
    for idx, sym in enumerate(ASSETS[3:]):
        res = auto.on_candle(
            symbol=sym,
            certified_signal="AGUARDAR",
            certified=False,
            suggestion="COMPRA",
            fresh=True,
            source="LIVE_WS",
            entry_close=100.0 + idx,
            now_ms=1_700_000_000_000,
        )
        assert res["opened"]["opened"] is True
    assert len(store.open_auto_trades()) == 10
    assert REAL_ORDERS == 0
    assert MARTINGALE == "1.0x_HARD_BLOCKED"
    assert LIVE_EXECUTION == "DISABLED"


def test_scanner_ranks_by_probability_and_skips_market_closed(tmp_path):
    hub = Hub(Store(tmp_path / "rank.db"))
    hub.auto.set_enabled(True)
    hub.auto.set_portfolio_mode(PORTFOLIO_MODE_3)
    now = 1_700_100_000_000
    for sym in ASSETS[:6]:
        _seed_trend(hub.store, sym, n=80, step=0.4)
        hub.last_rx[sym] = now

    probs_map = {
        ASSETS[0]: (0.95, True),   # mercado fechado -> ignorado mesmo com 95%
        ASSETS[1]: (0.62, False),
        ASSETS[2]: (0.81, False),
        ASSETS[3]: (0.76, False),
        ASSETS[4]: (0.88, False),
        ASSETS[5]: (0.68, False),
    }

    def panel(_interval):
        rows = []
        for sym in ASSETS:
            p_up, is_closed = probs_map.get(sym, (0.50, False))
            rows.append(
                {
                    "symbol": sym,
                    "p_up": p_up,
                    "p_down": 1.0 - p_up,
                    "threshold": 0.55,
                    "suggestion": "AGUARDAR",
                    "live_probability": True,
                    "marketClosed": is_closed,
                    "band": {
                        "n": 1000,
                        "hit_rate": p_up,
                        "wilson95": [max(0.01, p_up - 0.04), min(0.99, p_up + 0.04)],
                    },
                    "holdout_suggestions": {
                        "n": 1000,
                        "hits": int(p_up * 1000),
                        "hit_rate": p_up,
                        "wilson95": [max(0.01, p_up - 0.04), min(0.99, p_up + 0.04)],
                    },
                }
            )
        return {"rows": rows}

    hub.probability_panel = panel
    report = hub.scanner.scan(hub, now, force=True)
    opened_syms = {t["symbol"] for t in hub.store.open_auto_trades()}
    # Ranking continua disponível, mas probabilidades artificiais não podem
    # substituir holdout independente nem autorizar entrada.
    assert opened_syms == set()
    ranked_symbols = [row["symbol"] for row in report["ranked"]]
    assert ASSETS[0] in ranked_symbols
    assert report["portfolio_mode"] == PORTFOLIO_MODE_3
    assert report["max_assets_allowed"] == 3


def test_api_auto_portfolio_modes_and_live_decisions(tmp_path, monkeypatch):
    monkeypatch.setenv("TITAN_CONNECT", "0")
    store = Store(tmp_path / "api_modes.db")
    _seed_trend(store, "BTCUSDT.OTC", n=80, step=0.45)
    app = build_app(store)
    headers = _auth_headers()
    with TestClient(app) as client:
        assert client.get("/api/auto").status_code == 401
        initial = client.get("/api/auto", headers=headers)
        assert initial.status_code == 200
        body = initial.json()
        assert body["enabled"] is False
        assert body["portfolio_mode"] == PORTFOLIO_MODE_10
        assert body["max_assets_allowed"] == 4
        assert body["bankroll_asset_cap"] == 4
        assert body["real_orders"] == 0
        assert body["martingale"] == "1.0x_HARD_BLOCKED"
        assert body["min_stake"] == FIXED_STAKE

        # Troca para 3_ATIVOS sem alterar enabled
        r3 = client.post("/api/auto", json={"portfolio_mode": PORTFOLIO_MODE_3}, headers=headers)
        assert r3.status_code == 200
        assert r3.json()["portfolio_mode"] == PORTFOLIO_MODE_3
        assert r3.json()["max_assets_allowed"] == 3
        assert r3.json()["enabled"] is False

        # Troca para 10_ATIVOS e liga simultaneamente
        r10 = client.post("/api/auto", json={"enabled": True, "portfolio_mode": PORTFOLIO_MODE_10}, headers=headers)
        assert r10.status_code == 200
        assert r10.json()["portfolio_mode"] == PORTFOLIO_MODE_10
        assert r10.json()["max_assets_allowed"] == 4
        assert r10.json()["enabled"] is True

        # Modo inválido retorna 400
        bad = client.post("/api/auto", json={"portfolio_mode": "99_ATIVOS"}, headers=headers)
        assert bad.status_code == 400

        # Desliga novamente
        off = client.post("/api/auto", json={"enabled": False}, headers=headers)
        assert off.status_code == 200
        assert off.json()["enabled"] is False

        # /api/decisions popula probabilidades reais
        dec = client.get("/api/decisions", headers=headers)
        assert dec.status_code == 200
        rows = dec.json()["decisions"]
        assert len(rows) >= 1
        btc = next(item for item in rows if item["symbol"] == "BTCUSDT.OTC")
        assert 0.0 <= btc["p_up"] <= 1.0
        assert 0.0 <= btc["p_down"] <= 1.0
        assert btc["confidence"] >= 0.0
        assert btc["consensus"] >= 0.0
        assert "Modo Operação Liberada" in btc["justification"]

        # Frontend contém os botões 3 ativos e 10 ativos
        script = client.get("/static/app.js", headers=headers).text
        assert 'data-portfolio="3_ATIVOS"' in script
        assert 'data-portfolio="10_ATIVOS"' in script
        assert "3 ativos" in script
        assert "10 ativos" in script
        assert "setPortfolioMode" in script


def test_main_desk_operar_colors_and_portfolio_controls(tmp_path, monkeypatch):
    monkeypatch.setenv("TITAN_CONNECT", "0")
    app = build_app(Store(tmp_path / "desk_ui.db"))
    headers = _auth_headers()
    with TestClient(app) as client:
        page = client.get("/", headers=headers).text
        assert "/static/app.js?v=" in page and "/static/app.css?v=" in page
        assert "20261220i" in page
        assert 'id="dock"' in page and 'data-go="operar"' in page
        script = client.get("/static/app.js", headers=headers).text
        css = client.get("/static/app.css", headers=headers).text
        # Tela principal (desk/Radar): botões 3 ativos / 10 ativos
        assert 'id="desk-portfolio-modes"' in script
        assert 'id="desk-portfolio-note"' in script
        assert "Modo: 3 ativos (fixo)" in script
        assert "pela banca" in script
        assert 'closest("[data-portfolio]")' in script
        # Botão OPERAR de baixo e #auto-toggle: verde ON / vermelho OFF, nunca azul
        assert "paintOperarState" in script
        assert "OPERAR · ON" in script and "OPERAR · OFF" in script
        assert '.dock button[data-go="operar"].op-on' in css
        assert '.dock button[data-go="operar"].op-off' in css
        assert "#16a34a" in css and "#dc2626" in css
        assert client.get("/api/auto", headers=headers).json()["enabled"] is False


def test_reference_theme_ticker_equity_and_best_asset_focus():
    root = Path(__file__).resolve().parents[2] / "frontend"
    css = (root / "app.css").read_text(encoding="utf-8")
    script = (root / "app.js").read_text(encoding="utf-8")
    html = (root / "index.html").read_text(encoding="utf-8")
    for token in ("#0B0E14", "#00E5FF", "#20E5B6", "#B026FF", "#FF3366", "backdrop-filter: blur(14px)", "rgba(24, 28, 39, 0.78)"):
        assert token in css
    assert "20261220i" in html
    for marker in ('id="desk-ticker"', 'id="equity-card"', 'id="equity-curve"', 'id="signal-gauge"', 'id="best-asset-badge"'):
        assert marker in script
    # rótulo em português no cartão de saldo
    assert '<div class="k">DÓLAR</div>' in script
    assert "Wallet equity" not in script
    # gráfico foca o ativo de maior assertividade real, salvo escolha manual
    assert "bestAssertiveAsset" in script and "applyChartFocus" in script
    assert "state.manualAsset = true" in script
    assert "MAIOR ASSERTIVIDADE" in script
    assert "balance_after" in script
    # botão superior: verde OPERAR · ON / vermelho DESLIGAR · OFF
    assert "DESLIGAR · OFF" in script
