"""Protocolo congelado antes de ver o holdout. Não ajustar depois do resultado."""

from __future__ import annotations

import hashlib
import json

PROTOCOL = {
    "id": "titan-selective-v1",
    "dev_fraction": 0.60,
    "confirm_fraction": 0.20,
    "promo_fraction": 0.20,
    "search_fraction_of_dev": 0.35,
    "timeframes": ["1m", "5m", "15m", "30m", "1h"],
    "horizons": [1, 3, 5],
    "neural_timeframes": ["5m", "15m"],
    "neural_horizons": [1, 3],
    "tau_grid": [0.0, 0.02, 0.04, 0.06, 0.08, 0.10, 0.12, 0.15, 0.20, 0.25],
    "train_days": 4,
    "val_cal_days": 1,
    "val_tau_days": 1,
    "test_days": 1,
    # Janelas maiores apenas para 1h: 24 barras/dia não comportam 15 sinais com cobertura <=40%.
    "timeframe_windows": {"1h": {"val_tau_days": 2, "test_days": 2}},
    "step_days": 2,
    "min_signals_fold": 15,
    "min_folds": 3,
    "max_coverage": 0.40,
    "min_wilson_lb_select": 0.50,
    "confirm_min_signals": 30,
    "approval_alpha": 0.05,
    "bonferroni_across_assets": True,
    "quorum": 0.67,
    "min_voters": 3,
    "member_min_lb_gain": 0.01,
    "promotion_alpha": 0.05,
    "promotion_min_signals": 30,
    "retrain_min_interval_ms": 86_400_000,
    "retrain_min_new_resolved": 150,
    "suspend_min_sample": 30,
    "short_loss_streak_does_not_suspend": True,
    "max_neural_rows": 8000,
    "neural_epochs_cap": 4,
    "neural_search_metric": "brier",
    "neural_search_timeframe": "5m",
    "neural_search_horizon": 3,
    "stake_cap": 1.0,
    "min_stake": 0.50,
    "max_stake_fraction": 0.05,
    "reserve_fraction": 0.30,
    "max_exposure_fraction": 0.20,
    "correlation_block": 0.75,
    "start_balance": 20.0,
    "goal_stage1": 120.0,
    "goal_stage4": 1000.0,
    "max_consecutive_losses_halt": 4,
    "max_drawdown": 0.40,
    "daily_loss_fraction": 0.20,
    "llm_initial_weight": 0.0,
    "embargo": "horizon_bars",
    "label": "vertical_barrier_fixed_expiry",
    "winsor_quantiles": [0.01, 0.99],
}

NEURAL_GRID = (
    {"arch": "tcn", "channels": 8, "kernel": 3, "layers": 2, "dropout": 0.1, "seq_len": 32, "epochs": 4, "lr": 1e-3},
    {"arch": "tcn", "channels": 16, "kernel": 3, "layers": 2, "dropout": 0.1, "seq_len": 48, "epochs": 4, "lr": 1e-3},
    {"arch": "lstm", "hidden": 16, "layers": 1, "dropout": 0.1, "seq_len": 32, "epochs": 4, "lr": 1e-3},
    {"arch": "lstm", "hidden": 32, "layers": 1, "dropout": 0.1, "seq_len": 48, "epochs": 4, "lr": 1e-3},
    {"arch": "transformer", "d_model": 16, "heads": 2, "layers": 1, "dropout": 0.1, "seq_len": 32, "epochs": 4, "lr": 1e-3},
)

INTERVAL_MS = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000, "1h": 3_600_000}
BARS_PER_DAY = {"1m": 1440, "5m": 288, "15m": 96, "30m": 48, "1h": 24}
DAY_MS = 86_400_000


def window_days(interval: str, window: str) -> int:
    """Duração por timeframe; mantém o padrão global quando não há override."""
    overrides = PROTOCOL.get("timeframe_windows", {}).get(interval, {})
    return int(overrides.get(window, PROTOCOL[window]))


def protocol_sha256() -> str:
    payload = {"protocol": PROTOCOL, "neural_grid": list(NEURAL_GRID)}
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()
