import numpy as np

from app import engine


def _install_controlled_committee(monkeypatch, probability):
    names = ("tendencia", "candle", "momentum", "volatilidade", "suporte_resistencia", "pullback")
    votes = {
        name: (np.ones(30, dtype=float), np.full(30, probability, dtype=float))
        for name in names
    }
    monkeypatch.setattr(engine, "classical_votes", lambda *args: votes)
    monkeypatch.setattr(
        engine,
        "stack_votes",
        lambda current, selected: (
            np.vstack([current[name][0] for name in selected]),
            np.vstack([current[name][1] for name in selected]),
        ),
    )


def _decide(allow_unlocked_paper, data_quality=1.0):
    values = np.linspace(100.0, 101.0, 30)
    return engine.decide(
        "BTCUSDT.OTC",
        values,
        values + 1.0,
        values - 1.0,
        values,
        {"approved": False, "timeframe": "1m", "horizon": 1},
        data_quality,
        allow_unlocked_paper=allow_unlocked_paper,
    )


def test_engine_emits_unlocked_paper_signal_only_after_probability_and_quality_gates(monkeypatch):
    _install_controlled_committee(monkeypatch, 0.70)

    allowed = _decide(allow_unlocked_paper=True, data_quality=1.0)
    assert allowed["signal"] == "COMPRA"
    assert allowed["approved"] is False
    assert allowed["unlocked_paper_mode"] is True

    weak_probability = _decide(allow_unlocked_paper=True, data_quality=1.0)
    _install_controlled_committee(monkeypatch, 0.55)
    weak_probability = _decide(allow_unlocked_paper=True, data_quality=1.0)
    assert weak_probability["signal"] == "AGUARDAR"
    assert weak_probability["unlocked_paper_mode"] is True

    _install_controlled_committee(monkeypatch, 0.70)
    stale_data = _decide(allow_unlocked_paper=True, data_quality=0.69)
    assert stale_data["signal"] == "AGUARDAR"
    assert stale_data["unlocked_paper_mode"] is True


def test_engine_does_not_unlock_uncertified_asset_without_explicit_paper_flag(monkeypatch):
    _install_controlled_committee(monkeypatch, 0.70)

    decision = _decide(allow_unlocked_paper=False, data_quality=1.0)
    assert decision["signal"] == "AGUARDAR"
    assert decision["approved"] is False
    assert decision["unlocked_paper_mode"] is False
