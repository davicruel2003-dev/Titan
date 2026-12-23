import numpy as np
import pytest

from research.committee_candidates import RSI_CANDIDATES, rsi_reversal_votes


def test_rsi_reversal_candidate_is_contrarian_and_neutral_in_middle():
    rsi = np.array([20.0, 45.0, 50.0, 55.0, 80.0, np.nan, 101.0])
    direction, probability = rsi_reversal_votes(rsi, 45.0, 55.0)

    assert direction.tolist() == [1.0, 1.0, 0.0, -1.0, -1.0, 0.0, 0.0]
    assert probability[0] > 0.5
    assert probability[4] < 0.5
    assert probability[2] == 0.5
    assert probability[5] == 0.5
    assert probability[6] == 0.5


def test_rsi_candidate_grid_is_fixed_and_research_scoped():
    assert [c["name"] for c in RSI_CANDIDATES] == [
        "rsi_reversal_45_55",
        "rsi_reversal_40_60",
        "rsi_reversal_35_65",
    ]


@pytest.mark.parametrize("lower,upper", [(50, 60), (40, 50), (-1, 60), (40, 101), (60, 40)])
def test_invalid_rsi_thresholds_fail_closed(lower, upper):
    with pytest.raises(ValueError):
        rsi_reversal_votes(np.array([50.0]), lower, upper)


def test_rsi_input_must_be_one_dimensional():
    with pytest.raises(ValueError):
        rsi_reversal_votes(np.array([[20.0, 80.0]]), 45.0, 55.0)
