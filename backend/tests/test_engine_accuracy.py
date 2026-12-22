import numpy as np

from app.engine import decide


def _votes(directions, probabilities):
    names = ("tendencia", "candle", "momentum", "volatilidade", "suporte_resistencia", "pullback")
    return {
        name: (np.full(40, float(direction)), np.full(40, float(probability)))
        for name, direction, probability in zip(names, directions, probabilities)
    }


def test_unlocked_paper_requires_three_voters_and_67_percent_consensus(monkeypatch):
    monkeypatch.setattr(
        "app.engine.classical_votes",
        lambda *_: _votes([1, 1, 0, 0, 0, 0], [0.70, 0.70, 0.5, 0.5, 0.5, 0.5]),
    )
    result = decide("BTCUSDT.OTC", np.ones(40), np.ones(40), np.ones(40), np.ones(40),
                    {"approved": False}, 1.0, allow_unlocked_paper=True)
    assert result["signal"] == "AGUARDAR"


def test_unlocked_paper_accepts_consistent_three_voter_quorum(monkeypatch):
    monkeypatch.setattr(
        "app.engine.classical_votes",
        lambda *_: _votes([1, 1, 1, -1, 0, 0], [0.70, 0.70, 0.70, 0.30, 0.5, 0.5]),
    )
    result = decide("BTCUSDT.OTC", np.ones(40), np.ones(40), np.ones(40), np.ones(40),
                    {"approved": False}, 1.0, allow_unlocked_paper=True)
    assert result["signal"] == "COMPRA"
    assert result["consensus"] >= 0.67


def test_unlocked_paper_blocks_low_quality_data(monkeypatch):
    monkeypatch.setattr(
        "app.engine.classical_votes",
        lambda *_: _votes([1, 1, 1, -1, 0, 0], [0.70, 0.70, 0.70, 0.30, 0.5, 0.5]),
    )
    result = decide("BTCUSDT.OTC", np.ones(40), np.ones(40), np.ones(40), np.ones(40),
                    {"approved": False}, 0.69, allow_unlocked_paper=True)
    assert result["signal"] == "AGUARDAR"
