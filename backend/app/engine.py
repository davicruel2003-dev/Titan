"""Decisão ao vivo. Só opera ativo aprovado no artefato do estudo."""

from __future__ import annotations

import numpy as np

from app.committee import classical_votes, rationale_for, stack_votes
from app.safety import INSUFFICIENT

UNLOCKED_PROB_THRESHOLD = 0.56
UNLOCKED_CONSENSUS_THRESHOLD = 0.67


def _last_vote(direction: float, prob: float, name: str, weight: float) -> dict:
    side = "COMPRA" if direction > 0 else "VENDA" if direction < 0 else "ABSTÉM"
    return {
        "member": name,
        "direction": side,
        "p_up": float(prob),
        "weight": float(weight),
        "rationale": rationale_for(name, int(np.sign(direction)) if direction else 0, float(prob)),
    }


def decide(
    symbol: str,
    open_: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    asset_spec: dict | None,
    data_quality: float,
    *,
    allow_unlocked_paper: bool = False,
    market_closed: bool = False,
) -> dict:
    if not np.isfinite(data_quality) or not 0.0 <= data_quality <= 1.0:
        return _aguardar(symbol, "qualidade dos dados inválida — sinal bloqueado", 0.0, [])
    if market_closed:
        return _aguardar(symbol, "mercado fechado — ativo ignorado", data_quality, [])
    try:
        open_, high, low, close = (
            np.asarray(values, dtype=float) for values in (open_, high, low, close)
        )
    except (TypeError, ValueError):
        return _aguardar(symbol, "OHLC inválido — sinal bloqueado", data_quality, [])
    arrays = (open_, high, low, close)
    if any(values.ndim != 1 for values in arrays) or len({len(values) for values in arrays}) != 1:
        return _aguardar(symbol, "estrutura OHLC inconsistente — sinal bloqueado", data_quality, [])
    if len(close) < 30:
        return _aguardar(symbol, "candles insuficientes para uma decisão causal", data_quality, [])
    if any(not np.isfinite(values).all() for values in arrays):
        return _aguardar(symbol, "OHLC contém valor não finito — sinal bloqueado", data_quality, [])
    if any(np.any(values <= 0.0) for values in arrays):
        return _aguardar(symbol, "OHLC contém preço não positivo — sinal bloqueado", data_quality, [])
    if (
        np.any(high < np.maximum(open_, close))
        or np.any(low > np.minimum(open_, close))
        or np.any(high < low)
    ):
        return _aguardar(symbol, "relações OHLC impossíveis — sinal bloqueado", data_quality, [])
    votes = classical_votes(open_, high, low, close)
    # Volatilidade é filtro de regime derivado do momentum, não um voto direcional independente.
    names = [name for name in votes if name != "volatilidade"]
    if asset_spec is not None and not isinstance(asset_spec, dict):
        return _aguardar(symbol, "configuração do ativo inválida — sinal bloqueado", data_quality, [])
    spec = asset_spec or {}
    weights_map = spec.get("weights", {})
    if "weights" in spec and weights_map is None:
        return _aguardar(symbol, "mapa de pesos inválido — sinal bloqueado", data_quality, [])
    if not isinstance(weights_map, dict):
        return _aguardar(symbol, "mapa de pesos inválido — sinal bloqueado", data_quality, [])
    weights_list = []
    for name in names:
        raw_weight = weights_map.get(name, 0.0)
        if isinstance(raw_weight, bool):
            return _aguardar(symbol, "peso do comitê inválido — sinal bloqueado", data_quality, [])
        try:
            weight = float(raw_weight)
        except (TypeError, ValueError, OverflowError):
            return _aguardar(symbol, "peso do comitê inválido — sinal bloqueado", data_quality, [])
        if not np.isfinite(weight) or weight < 0.0:
            return _aguardar(symbol, "peso do comitê inválido — sinal bloqueado", data_quality, [])
        weights_list.append(weight)
    weights = np.asarray(weights_list, dtype=float)
    try:
        tau = float(spec.get("tau", 1.0))
    except (TypeError, ValueError, OverflowError):
        return _aguardar(symbol, "limiar de confiança inválido — sinal bloqueado", data_quality, [])
    if not np.isfinite(tau) or not 0.0 <= tau <= 1.0:
        return _aguardar(symbol, "limiar de confiança fora do intervalo — sinal bloqueado", data_quality, [])
    dirs, probs = stack_votes(votes, names)
    from app.committee import chair_arrays

    approved = bool(spec.get("approved"))
    unlocked_mode = bool(allow_unlocked_paper and not approved)
    if unlocked_mode:
        # Paper desbloqueado continua experimental: exige três votos e 67% de consenso.
        eff_weights = weights if float(weights.sum()) > 0 else np.ones(len(names), dtype=float)
        chair = chair_arrays(
            dirs[:, -1:],
            probs[:, -1:],
            eff_weights,
            tau=UNLOCKED_PROB_THRESHOLD - 0.5,
            quorum=UNLOCKED_CONSENSUS_THRESHOLD,
            min_voters=3,
        )
        signal = str(chair["signal"][0])
        p_up = float(chair["p_up"][0])
        consensus = float(chair["consensus"][0])
        shown_weights = eff_weights
    else:
        chair = chair_arrays(dirs[:, -1:], probs[:, -1:], weights, tau)
        signal = str(chair["signal"][0])
        p_up = float(chair["p_up"][0])
        consensus = float(chair["consensus"][0])
        shown_weights = weights
    listed = [
        _last_vote(float(dirs[i, -1]), float(probs[i, -1]), names[i], float(shown_weights[i]))
        for i in range(len(names))
    ]
    high_volatility = bool(
        votes["volatilidade"][0][-1] == 0 and votes["momentum"][0][-1] != 0
    )
    listed.append(
        {
            "member": "volatilidade",
            "direction": "ABSTÉM",
            "p_up": 0.5,
            "weight": 0.0,
            "filter_state": "ALTA" if high_volatility else "NORMAL",
            "rationale": (
                "filtro de regime de alta volatilidade; não conta como voto independente"
                if high_volatility
                else "filtro de volatilidade normal; não conta como voto independente"
            ),
        }
    )
    listed.append(
        {
            "member": "ollama",
            "direction": "ABSTÉM",
            "p_up": 0.5,
            "weight": 0.0,
            "rationale": "peso zero até validação forward; desligado se OLLAMA_ENABLED não for 1",
        }
    )
    listed.append(
        {
            "member": "gemini_free",
            "direction": "ABSTÉM",
            "p_up": 0.5,
            "weight": 0.0,
            "rationale": "peso zero até validação forward; só com chave gratuita do usuário",
        }
    )
    p_down = 1.0 - p_up
    confidence = abs(p_up - 0.5) * 2.0 * data_quality * max(consensus, 0.0)
    if data_quality < 0.70:
        signal = "AGUARDAR"
        reason = "dados atrasados ou incompletos — sinal bloqueado"
    elif high_volatility:
        signal = "AGUARDAR"
        reason = "volatilidade acima do limite do regime — sinal bloqueado"
    elif unlocked_mode:
        reason = (
            f"Modo Operação Liberada (Paper — sem trava de certificação) · "
            f"P(alta) {p_up * 100:.1f}% · P(baixa) {p_down * 100:.1f}% · "
            f"confiança {confidence * 100:.1f}% · consenso {consensus * 100:.0f}%"
        )
    elif not approved:
        signal = "AGUARDAR"
        reason = spec.get("reason") or INSUFFICIENT
    else:
        reason = "quórum e limiar do campeão congelado" if signal != "AGUARDAR" else "sem quórum ou abaixo do limiar"
    regime = "ALTA_VOLATILIDADE" if votes["volatilidade"][0][-1] == 0 and votes["momentum"][0][-1] != 0 else (
        "TENDENCIA_ALTA" if votes["tendencia"][0][-1] > 0 else "TENDENCIA_BAIXA" if votes["tendencia"][0][-1] < 0 else "LATERAL"
    )
    return {
        "symbol": symbol,
        "signal": signal,
        "p_up": p_up,
        "p_down": p_down,
        "confidence": confidence,
        "consensus": consensus,
        "regime": regime,
        "data_quality": data_quality,
        "justification": reason,
        "votes": listed,
        "timeframe": spec.get("timeframe") or "5m",
        "horizon": spec.get("horizon") or 1,
        "approved": approved,
        "unlocked_paper_mode": unlocked_mode,
        "certificate": spec.get("certificate") or {"status": INSUFFICIENT, "symbol": symbol},
    }


def _aguardar(symbol: str, reason: str, data_quality: float, votes: list) -> dict:
    return {
        "symbol": symbol,
        "signal": "AGUARDAR",
        "p_up": 0.5,
        "p_down": 0.5,
        "confidence": 0.0,
        "consensus": 0.0,
        "regime": "INDEFINIDO",
        "data_quality": data_quality,
        "justification": reason,
        "votes": votes,
        "timeframe": "5m",
        "horizon": 1,
        "approved": False,
        "certificate": {"status": INSUFFICIENT, "symbol": symbol},
    }
