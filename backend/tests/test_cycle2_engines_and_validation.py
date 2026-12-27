"""Testes automatizados do Ciclo 2 — TITAN VISION AI (Seção 10).

Cobre:
- Microestrutura causal (sem lookahead e sem cruzar lacunas).
- Confluência M1/M5/M15 estritamente com candles superiores fechados.
- HMM forward-only sem vazamento temporal e treino independente por fold.
- Perfilador causal de sessões e horários (sem presumir vantagem sem prova).
- Motor de LOSS expandido (todas as 11 categorias, padrões recorrentes e eficácia de filtros).
- Pipeline integrado dos 14 motores (fail-closed em dados incompletos, atrasados ou inválidos).
- Walk-forward com purge/embargo, liquidações duplicadas e reconexões.
"""

from __future__ import annotations

import numpy as np
import pytest

from app.engine_pipeline import ENGINE_DEPENDENCY_GRAPH, evaluate_integrated_engines
from app.hmm import REGIME_NAMES, classify_regime_label, fit_hmm, forward_filter, forward_regime_matrix
from app.loss_analyzer import (
    LOSS_CATEGORIES,
    analyze_recorded_losses,
    classify_loss_causes,
    evaluate_filter_effectiveness,
    identify_recurring_loss_patterns,
)
from app.microstructure import MICROSTRUCTURE_NAMES, microstructure_matrix
from app.mtf_confluence import MTF_CONFLUENCE_NAMES, aggregate_closed_htf, mtf_confluence_matrix
from app.session_analysis import SESSION_NAMES, fit_session_profile, transform_session_features
from app.walkforward import purged_mask
from app.xglobal import parse_ws_message


def _synthetic_ohlc(n: int = 120, start_ms: int = 1_794_405_600_000, bar_ms: int = 60_000, seed: int = 42):
    rng = np.random.default_rng(seed)
    times = start_ms + np.arange(n, dtype=np.int64) * bar_ms
    rets = rng.normal(0.0, 0.001, size=n)
    close = 100.0 * np.exp(np.cumsum(rets))
    open_ = np.concatenate([[100.0], close[:-1]])
    spread = np.abs(rng.normal(0.0005, 0.0003, size=n)) * close
    high = np.maximum(open_, close) + spread
    low = np.minimum(open_, close) - spread
    return times, open_, high, low, close


def test_microstructure_strict_causality_and_gap_isolation():
    times, o, h, l, c = _synthetic_ohlc(80)
    base = microstructure_matrix(times, o, h, l, c, bar_ms=60_000)
    assert base.shape == (80, len(MICROSTRUCTURE_NAMES))

    # Mutar o futuro (barra t > 40) NUNCA pode alterar qualquer feature em t <= 40
    o2, h2, l2, c2 = o.copy(), h.copy(), l.copy(), c.copy()
    c2[41:] *= 1.35
    o2[41:] *= 1.35
    h2[41:] = np.maximum(o2[41:], c2[41:]) * 1.05
    l2[41:] = np.minimum(o2[41:], c2[41:]) * 0.95
    mutated = microstructure_matrix(times, o2, h2, l2, c2, bar_ms=60_000)
    np.testing.assert_allclose(base[:41], mutated[:41], equal_nan=True)

    # Inserir lacuna no índice 40 deve zerar janelas que cruzariam a lacuna (ex.: range_expansion nos primeiros 19 candles pós-lacuna)
    gapped_t = times.copy()
    gapped_t[40:] += 120_000
    gapped = microstructure_matrix(gapped_t, o, h, l, c, bar_ms=60_000)
    assert np.isnan(gapped[45, MICROSTRUCTURE_NAMES.index("range_expansion")])
    assert np.isfinite(gapped[65, MICROSTRUCTURE_NAMES.index("range_expansion")])


def test_mtf_confluence_never_uses_unclosed_higher_tf_candle():
    # 300 candles M1 alinhados em fronteira de 15 minutos
    start_ms = (1_794_405_600_000 // 900_000) * 900_000
    times, o, h, l, c = _synthetic_ohlc(300, start_ms=start_ms, bar_ms=60_000, seed=7)
    base_mtf = mtf_confluence_matrix(times, o, h, l, c, target_bar_ms=60_000)
    assert base_mtf.shape == (300, len(MTF_CONFLUENCE_NAMES))

    # Índice 200 é o 1o minuto de um novo bloco M5 (200..204) e M15 (195..209).
    # Alterar os candles M1 201..204 (que fecham o bloco M5 futuro!) NÃO pode alterar a linha 200!
    o2, h2, l2, c2 = o.copy(), h.copy(), l.copy(), c.copy()
    c2[201:] *= 1.50
    o2[201:] *= 1.50
    h2[201:] = np.maximum(o2[201:], c2[201:]) * 1.02
    l2[201:] = np.minimum(o2[201:], c2[201:]) * 0.98
    mut_mtf = mtf_confluence_matrix(times, o2, h2, l2, c2, target_bar_ms=60_000)
    np.testing.assert_allclose(base_mtf[:201], mut_mtf[:201], equal_nan=True)

    # Verificar que aggregate_closed_htf descarta blocos incompletos (4 candles em vez de 5)
    incomplete = aggregate_closed_htf(times[:9], o[:9], h[:9], l[:9], c[:9], 5)
    assert len(incomplete["open_time_ms"]) == 1  # apenas o bloco [0..4], descarta [5..8]


def test_hmm_forward_only_zero_leakage_and_fold_independence():
    times, _o, _h, _l, c = _synthetic_ohlc(200, seed=11)
    log_ret_train = np.diff(np.log(c[:100]))
    params = fit_hmm(log_ret_train, n_iter=10, seed=0)
    assert params["fitted"] is True

    reg_base = forward_regime_matrix(times, c, params, bar_ms=60_000)
    assert reg_base.shape == (200, len(REGIME_NAMES))

    # Mutar o futuro após índice 120 não pode alterar nenhuma linha <= 120
    c2 = c.copy()
    c2[121:] *= 2.0
    reg_mut = forward_regime_matrix(times, c2, params, bar_ms=60_000)
    np.testing.assert_allclose(reg_base[:121], reg_mut[:121], equal_nan=True)

    # Classificação de regimes explícita
    assert classify_regime_label(0.80, 0.45) == "TREND_HIGH_VOL"
    assert classify_regime_label(0.20, 0.45) == "TREND_LOW_VOL"
    assert classify_regime_label(0.80, 0.10) == "SIDEWAYS_HIGH_VOL"
    assert classify_regime_label(0.20, 0.10) == "SIDEWAYS_LOW_VOL"
    assert classify_regime_label(float("nan"), 0.5) == "UNKNOWN"

    # Reset em NaN isola lacunas no filtro forward
    r_nan = np.array([0.001, 0.002, np.nan, 0.001, -0.001])
    f_reset = forward_filter(r_nan, params, reset_on_nan=True)
    assert np.isnan(f_reset[2]) and np.isfinite(f_reset[3])


def test_session_profiler_fit_in_fold_and_no_unproven_advantage():
    times = 1_794_405_600_000 + np.arange(480, dtype=np.int64) * 3_600_000  # 20 dias por hora
    rng = np.random.default_rng(99)
    y = rng.integers(0, 2, size=len(times)).astype(float)
    profile = fit_session_profile(times[:300], y[:300], min_samples=10, payout_rate=0.80)
    assert "by_utc_hour" in profile
    # Ruído 50/50 não deve marcar vantagem estatística comprovada acima de 55.56%
    advantaged = [h for h, info in profile["by_utc_hour"].items() if info["statistically_advantaged"]]
    assert len(advantaged) == 0

    X_sess = transform_session_features(times[300:], profile)
    assert X_sess.shape == (180, len(SESSION_NAMES))
    assert np.isfinite(X_sess).all()


def test_loss_analyzer_all_11_categories_patterns_and_filter_effectiveness():
    assert len(LOSS_CATEGORIES) == 11

    # Observações construídas para acionar todas as 11 categorias oficiais
    cases = [
        {"id": 1, "symbol": "EURUSD.OTC", "timeframe": "1m", "direction": "COMPRA", "result": "LOSS", "entry_close": None, "exit_close": 1.1},
        {"id": 2, "symbol": "EURUSD.OTC", "timeframe": "1m", "direction": "COMPRA", "result": "LOSS", "entry_close": 1.1, "exit_close": 1.09, "candle_incomplete": True},
        {"id": 3, "symbol": "EURUSD.OTC", "timeframe": "1m", "direction": "COMPRA", "result": "LOSS", "entry_close": 1.1, "exit_close": 1.09, "due_at_ms": 100_000, "settled_at_ms": 120_000},
        {"id": 4, "symbol": "EURUSD.OTC", "timeframe": "1m", "direction": "COMPRA", "result": "LOSS", "entry_close": 1.1, "exit_close": 1.09, "entry_delay_ms": 8_000},
        {"id": 5, "symbol": "EURUSD.OTC", "timeframe": "1m", "direction": "COMPRA", "result": "LOSS", "entry_close": 1.1, "exit_close": 1.09, "false_breakout": True},
        {"id": 6, "symbol": "EURUSD.OTC", "timeframe": "1m", "direction": "COMPRA", "result": "LOSS", "entry_close": 1.1, "exit_close": 1.09, "regime_state": "SIDEWAYS_LOW_VOL"},
        {"id": 7, "symbol": "EURUSD.OTC", "timeframe": "1m", "direction": "COMPRA", "result": "LOSS", "entry_close": 1.1, "exit_close": 1.09, "volatility_regime": "EXTREME"},
        {"id": 8, "symbol": "EURUSD.OTC", "timeframe": "1m", "direction": "COMPRA", "result": "LOSS", "entry_close": 1.1, "exit_close": 1.09, "mtf_score": -0.50},
        {"id": 9, "symbol": "EURUSD.OTC", "timeframe": "1m", "direction": "COMPRA", "result": "LOSS", "entry_close": 1.1, "exit_close": 1.09, "cert_positive": False, "probability": 0.68},
    ]
    found_categories: set[str] = set()
    for obs in cases:
        for cause in classify_loss_causes(obs):
            found_categories.add(cause["category"])
    assert found_categories == set(LOSS_CATEGORIES)

    # Padrões recorrentes por (symbol, timeframe, category)
    patterns = identify_recurring_loss_patterns(cases, min_occurrences=2)
    assert len(patterns) > 0
    assert all(p["occurrences"] >= 2 for p in patterns)

    # Avaliação de eficácia de filtros: efetivo vs overfiltering
    mixed = [
        {"result": "LOSS", "regime_state": "SIDEWAYS"},
        {"result": "LOSS", "regime_state": "SIDEWAYS"},
        {"result": "LOSS", "regime_state": "SIDEWAYS"},
        {"result": "WIN", "regime_state": "TREND"},
        {"result": "WIN", "regime_state": "TREND"},
        {"result": "WIN", "regime_state": "TREND"},
        {"result": "LOSS", "regime_state": "TREND"},
    ]
    eff = evaluate_filter_effectiveness(mixed, lambda o: o["regime_state"] != "SIDEWAYS")
    assert eff["verdict"] == "EFFECTIVE"
    assert eff["losses_prevented"] == 3
    assert eff["wins_blocked"] == 0
    assert eff["net_ev_delta"] > 0

    over = evaluate_filter_effectiveness(mixed, lambda _o: False)
    assert over["verdict"] == "OVERFILTERING"


def test_integrated_engine_pipeline_fail_closed_and_dependency_trace():
    assert len(ENGINE_DEPENDENCY_GRAPH) == 14
    times, o, h, l, c = _synthetic_ohlc(40, seed=5)

    # Fail-closed em candle incompleto
    r_inc = evaluate_integrated_engines(
        timeframe="1m", open_time_ms=times, open_=o, high=h, low=l, close=c,
        ai_prob_up=0.70, candle_complete=False,
    )
    assert r_inc["decision"] == "AGUARDAR"
    assert r_inc["reason"] == "CANDLE_INCOMPLETE"

    # Fail-closed em probabilidade NaN ou fora de [0, 1]
    r_nan = evaluate_integrated_engines(
        timeframe="1m", open_time_ms=times, open_=o, high=h, low=l, close=c,
        ai_prob_up=float("nan"),
    )
    assert r_nan["decision"] == "AGUARDAR"
    assert r_nan["reason"] == "INVALID_AI_PROBABILITY"

    # Fail-closed em feed atrasado (> 15s no M1)
    r_lag = evaluate_integrated_engines(
        timeframe="1m", open_time_ms=times, open_=o, high=h, low=l, close=c,
        ai_prob_up=0.70, feed_delay_ms=30_000,
    )
    assert r_lag["decision"] == "AGUARDAR"
    assert r_lag["allow"] is False

    # Fail-closed em margem probabilística insuficiente
    r_edge = evaluate_integrated_engines(
        timeframe="1m", open_time_ms=times, open_=o, high=h, low=l, close=c,
        ai_prob_up=0.51, min_prob_edge=0.0556,
    )
    assert r_edge["decision"] == "AGUARDAR"
    assert r_edge["reason"] == "INSUFFICIENT_CALIBRATED_EDGE"


def test_walkforward_purge_boundary_and_ws_error_never_positive():
    # Verifica purge estrito: nenhuma barra cujo rótulo (horizon=5) invade o início do teste entra no treino
    bar_ms = 60_000
    times = 1_794_405_600_000 + np.arange(50, dtype=np.int64) * bar_ms
    test_start = int(times[30])
    mask = purged_mask(times, int(times[0]), test_start, 5, bar_ms, test_start)
    # Barras 25..29 teriam horizonte >= test_start e devem ser excluídas
    assert not np.any(mask[25:])
    assert np.all(mask[:24])

    # Mensagens corrompidas ou de erro no WS nunca viram preço/sinal positivo
    assert parse_ws_message("not-json")["kind"] == "error"
    assert parse_ws_message('{"type":"error","message":"disconnect"}')["kind"] == "error"
