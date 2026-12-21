from __future__ import annotations

import numpy as np

from research.run_probabilities import audit_npz
from app.safety import ASSETS


def _write_npz(path, start_ms: int, end_ms: int, requested_days: int = 60):
    arrays = {
        "__requested_history_days": np.array([requested_days], dtype=np.int64),
        "__requested_start_ms": np.array([end_ms - requested_days * 86_400_000], dtype=np.int64),
        "__requested_end_ms": np.array([end_ms], dtype=np.int64),
        "__download_finished_ms": np.array([end_ms + 1_000], dtype=np.int64),
    }
    for symbol in ASSETS:
        t = np.array([start_ms, start_ms + 60_000, end_ms], dtype=np.int64)
        arrays[f"{symbol}_t"] = t
        arrays[f"{symbol}_o"] = np.array([1.0, 1.0, 1.0])
        arrays[f"{symbol}_h"] = np.array([1.1, 1.1, 1.1])
        arrays[f"{symbol}_l"] = np.array([0.9, 0.9, 0.9])
        arrays[f"{symbol}_c"] = np.array([1.0, 1.0, 1.0])
        arrays[f"{symbol}_v"] = np.array([1.0, 1.0, 1.0])
    np.savez_compressed(path, **arrays)


def test_audit_marks_short_provider_history_as_partial(tmp_path):
    end = 1_800_000_000_000
    start = end - int(30.8 * 86_400_000)
    path = tmp_path / "partial.npz"
    _write_npz(path, start, end)

    audit = audit_npz(path)

    assert audit["requested_history_days"] == 60
    assert audit["coverage_summary"]["status"] == "PARCIAL"
    assert audit["coverage_summary"]["minimum_actual_days"] < 31
    assert audit["coverage_summary"]["minimum_coverage_ratio"] < 0.52


def test_audit_marks_requested_history_as_complete_when_coverage_is_sufficient(tmp_path):
    end = 1_800_000_000_000
    start = end - int(58 * 86_400_000)
    path = tmp_path / "complete.npz"
    _write_npz(path, start, end, requested_days=60)

    audit = audit_npz(path)

    assert audit["coverage_summary"]["status"] == "COMPLETO"
    assert audit["coverage_summary"]["minimum_coverage_ratio"] >= 0.90
