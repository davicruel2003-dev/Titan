"""Inteligência de Regime Causal — Ciclos 75–76 (BOCPD, HMM 2-3 Estados, Sobrevivência Kaplan-Meier).

Regras estritas:
- Execução 100% causal (apenas observações até o instante t).
- BOCPD atua EXCLUSIVAMENTE como controle de confiabilidade / abstenção, NUNCA como sinal automático de reversão.
- HMM simplificado (2 ou 3 estados) utiliza filtro forward causal P(s_t | x_{1:t}) sem suavização futura.
- Análise de sobrevivência (Kaplan-Meier) trata corretamente regimes em andamento censurados à direita.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

import numpy as np


@dataclass(frozen=True)
class BOCPDState:
    change_point_prob: float
    expected_run_length: float
    map_run_length: int
    time_since_last_change: int
    regime_stable: bool
    reliability_veto: bool
    usage_policy: str = "RELIABILITY_CONTROL_ONLY_NOT_REVERSAL_SIGNAL"

    def to_dict(self) -> dict[str, Any]:
        return {
            "change_point_prob": round(self.change_point_prob, 6),
            "expected_run_length": round(self.expected_run_length, 4),
            "map_run_length": self.map_run_length,
            "time_since_last_change": self.time_since_last_change,
            "regime_stable": self.regime_stable,
            "reliability_veto": self.reliability_veto,
            "usage_policy": self.usage_policy,
        }


class BayesianOnlineChangePointDetector:
    """BOCPD causal (Adams & MacKay, 2007) com prior conjugado Normal-Inverse-Gamma.

    Retorna probabilidade de mudança de regime e veto de confiabilidade (nunca sinal direcional).
    """

    def __init__(
        self,
        *,
        hazard_lambda: float = 80.0,
        mu0: float = 0.0,
        kappa0: float = 1.0,
        alpha0: float = 1.0,
        beta0: float = 1.0,
        max_run_length: int = 200,
        short_run_threshold: int = 5,
        cp_veto_threshold: float = 0.35,
        min_stable_run: int = 10,
    ) -> None:
        self.hazard = 1.0 / max(2.0, float(hazard_lambda))
        self.mu0 = float(mu0)
        self.kappa0 = max(1e-6, float(kappa0))
        self.alpha0 = max(1e-6, float(alpha0))
        self.beta0 = max(1e-6, float(beta0))
        self.max_run_length = max(10, int(max_run_length))
        self.short_run_threshold = max(1, int(short_run_threshold))
        self.cp_veto_threshold = float(cp_veto_threshold)
        self.min_stable_run = max(1, int(min_stable_run))
        self.reset()

    def reset(self) -> None:
        self._r_probs = np.array([1.0], dtype=float)
        self._mu = np.array([self.mu0], dtype=float)
        self._kappa = np.array([self.kappa0], dtype=float)
        self._alpha = np.array([self.alpha0], dtype=float)
        self._beta = np.array([self.beta0], dtype=float)
        self._time_since_last_change = 0
        self._step = 0

    @staticmethod
    def _student_t_pdf(x: float, df: np.ndarray, loc: np.ndarray, scale: np.ndarray) -> np.ndarray:
        z = (x - loc) / np.maximum(scale, 1e-9)
        log_c = (
            np.vectorize(math.lgamma)((df + 1.0) * 0.5)
            - np.vectorize(math.lgamma)(df * 0.5)
            - 0.5 * np.log(df * math.pi)
            - np.log(np.maximum(scale, 1e-9))
        )
        log_p = log_c - 0.5 * (df + 1.0) * np.log1p((z * z) / np.maximum(df, 1e-9))
        return np.exp(np.clip(log_p, -60.0, 20.0))

    def update(self, x: float) -> BOCPDState:
        if not math.isfinite(float(x)):
            return BOCPDState(
                change_point_prob=1.0,
                expected_run_length=0.0,
                map_run_length=0,
                time_since_last_change=0,
                regime_stable=False,
                reliability_veto=True,
            )

        xv = float(x)
        self._step += 1
        df = 2.0 * self._alpha
        scale = np.sqrt(self._beta * (self._kappa + 1.0) / (self._alpha * self._kappa))
        pred_probs = self._student_t_pdf(xv, df, self._mu, scale)

        growth = self._r_probs * pred_probs * (1.0 - self.hazard)
        cp_mass = float(np.sum(self._r_probs * pred_probs * self.hazard))

        new_r = np.empty(len(growth) + 1, dtype=float)
        new_r[0] = cp_mass
        new_r[1:] = growth
        total = float(np.sum(new_r))
        if total <= 0.0 or not math.isfinite(total):
            new_r = np.zeros_like(new_r)
            new_r[0] = 1.0
        else:
            new_r /= total

        # Conjugate updates for growing run lengths
        kappa_new = self._kappa + 1.0
        mu_new = (self._kappa * self._mu + xv) / kappa_new
        alpha_new = self._alpha + 0.5
        beta_new = self._beta + (self._kappa * (xv - self._mu) ** 2) / (2.0 * kappa_new)

        self._mu = np.concatenate(([self.mu0], mu_new))
        self._kappa = np.concatenate(([self.kappa0], kappa_new))
        self._alpha = np.concatenate(([self.alpha0], alpha_new))
        self._beta = np.concatenate(([self.beta0], beta_new))
        self._r_probs = new_r

        if len(self._r_probs) > self.max_run_length:
            # Truncate tail cleanly while preserving probability mass
            tail = float(np.sum(self._r_probs[self.max_run_length - 1 :]))
            self._r_probs = self._r_probs[: self.max_run_length]
            self._r_probs[-1] = tail
            self._mu = self._mu[: self.max_run_length]
            self._kappa = self._kappa[: self.max_run_length]
            self._alpha = self._alpha[: self.max_run_length]
            self._beta = self._beta[: self.max_run_length]

        run_idx = np.arange(len(self._r_probs), dtype=float)
        expected_rl = float(np.sum(run_idx * self._r_probs))
        map_rl = int(np.argmax(self._r_probs))
        k_cut = min(len(self._r_probs), self.short_run_threshold + 1)
        cp_prob = float(np.sum(self._r_probs[:k_cut]))

        if cp_prob >= self.cp_veto_threshold or map_rl <= self.short_run_threshold:
            self._time_since_last_change = 0
        else:
            self._time_since_last_change += 1

        regime_stable = (cp_prob < self.cp_veto_threshold) and (self._time_since_last_change >= self.min_stable_run)
        reliability_veto = not regime_stable

        return BOCPDState(
            change_point_prob=cp_prob,
            expected_run_length=expected_rl,
            map_run_length=map_rl,
            time_since_last_change=self._time_since_last_change,
            regime_stable=regime_stable,
            reliability_veto=reliability_veto,
        )

    def evaluate_series(self, values: np.ndarray) -> dict[str, np.ndarray]:
        self.reset()
        arr = np.asarray(values, dtype=float)
        n = len(arr)
        cp_prob = np.zeros(n, dtype=float)
        exp_rl = np.zeros(n, dtype=float)
        tslc = np.zeros(n, dtype=int)
        veto = np.zeros(n, dtype=bool)
        for i in range(n):
            st = self.update(float(arr[i]))
            cp_prob[i] = st.change_point_prob
            exp_rl[i] = st.expected_run_length
            tslc[i] = st.time_since_last_change
            veto[i] = st.reliability_veto
        return {
            "change_point_prob": cp_prob,
            "expected_run_length": exp_rl,
            "time_since_last_change": tslc,
            "reliability_veto": veto,
        }


class SimplifiedCausalHMM:
    """HMM causal simplificado de 2 ou 3 estados (sem inflar número de estados).

    2 estados: COMPRESSION, EXPANSION
    3 estados: COMPRESSION, TREND, EXPANSION
    Ajuste apenas no fold de treino; inferência estritamente forward P(s_t | x_{1:t}).
    """

    STATE_NAMES_2 = ("COMPRESSION", "EXPANSION")
    STATE_NAMES_3 = ("COMPRESSION", "TREND", "EXPANSION")

    def __init__(self, n_states: int = 3, *, self_transition: float = 0.92) -> None:
        if n_states not in (2, 3):
            raise ValueError("SimplifiedCausalHMM suporta apenas 2 ou 3 estados.")
        self.n_states = int(n_states)
        self.state_names = self.STATE_NAMES_2 if self.n_states == 2 else self.STATE_NAMES_3
        p_stay = min(0.99, max(0.50, float(self_transition)))
        p_leave = (1.0 - p_stay) / (self.n_states - 1)
        self._trans = np.full((self.n_states, self.n_states), p_leave, dtype=float)
        np.fill_diagonal(self._trans, p_stay)
        self._pi = np.full(self.n_states, 1.0 / self.n_states, dtype=float)
        self._means = np.zeros((self.n_states, 2), dtype=float)
        self._vars = np.ones((self.n_states, 2), dtype=float)
        self._fitted = False

    def fit(self, vol_series: np.ndarray, abs_drift_series: np.ndarray) -> "SimplifiedCausalHMM":
        v = np.asarray(vol_series, dtype=float)
        d = np.asarray(abs_drift_series, dtype=float)
        ok = np.isfinite(v) & np.isfinite(d)
        v = v[ok]
        d = d[ok]
        if len(v) < 30:
            self._fitted = False
            return self

        if self.n_states == 2:
            q50 = float(np.quantile(v, 0.50))
            masks = [v <= q50, v > q50]
        else:
            q33, q67 = np.quantile(v, [0.33, 0.67])
            masks = [v <= q33, (v > q33) & (v <= q67), v > q67]

        X = np.column_stack([v, d])
        for s, m in enumerate(masks):
            sub = X[m] if np.sum(m) >= 5 else X
            self._means[s] = np.mean(sub, axis=0)
            self._vars[s] = np.maximum(np.var(sub, axis=0), 1e-6)
        self._fitted = True
        return self

    def _emission_probs(self, x_row: np.ndarray) -> np.ndarray:
        diff2 = (x_row[None, :] - self._means) ** 2
        log_p = -0.5 * np.sum(np.log(2.0 * math.pi * self._vars) + diff2 / self._vars, axis=1)
        log_p -= float(np.max(log_p))
        p = np.exp(np.clip(log_p, -60.0, 0.0))
        return np.maximum(p, 1e-12)

    def filter_causal(self, vol_series: np.ndarray, abs_drift_series: np.ndarray) -> dict[str, np.ndarray]:
        v = np.asarray(vol_series, dtype=float)
        d = np.asarray(abs_drift_series, dtype=float)
        n = len(v)
        post = np.full((n, self.n_states), 1.0 / self.n_states, dtype=float)
        states = np.zeros(n, dtype=int)
        if not self._fitted or n == 0:
            return {"posteriors": post, "states": states}

        alpha = self._pi.copy()
        for t in range(n):
            if not (math.isfinite(float(v[t])) and math.isfinite(float(d[t]))):
                post[t] = alpha
                states[t] = int(np.argmax(alpha))
                continue
            pred = alpha @ self._trans
            em = self._emission_probs(np.array([v[t], d[t]], dtype=float))
            alpha = pred * em
            s = float(np.sum(alpha))
            if s <= 0.0 or not math.isfinite(s):
                alpha = self._pi.copy()
            else:
                alpha /= s
            post[t] = alpha
            states[t] = int(np.argmax(alpha))
        return {"posteriors": post, "states": states}


class RegimeDurationSurvival:
    """Estimador de sobrevivência Kaplan-Meier com censura à direita para duração de regimes.

    Trata explicitamente regimes em andamento no fim do fold como censurados (event_observed=False).
    """

    def __init__(self) -> None:
        self._times: np.ndarray = np.array([], dtype=int)
        self._survival: np.ndarray = np.array([], dtype=float)
        self._hazard: np.ndarray = np.array([], dtype=float)
        self._n_episodes: int = 0
        self._n_censored: int = 0

    @staticmethod
    def extract_episodes(state_sequence: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Extrai (durações, event_observed) de uma sequência discreta de estados.

        O último episódio em andamento é sempre marcado como censurado à direita (False).
        """
        seq = np.asarray(state_sequence, dtype=int)
        if len(seq) == 0:
            return np.array([], dtype=int), np.array([], dtype=bool)
        durations: list[int] = []
        observed: list[bool] = []
        cur = int(seq[0])
        run = 1
        for i in range(1, len(seq)):
            if int(seq[i]) == cur:
                run += 1
            else:
                durations.append(run)
                observed.append(True)
                cur = int(seq[i])
                run = 1
        # Ongoing regime at boundary -> right-censored
        durations.append(run)
        observed.append(False)
        return np.array(durations, dtype=int), np.array(observed, dtype=bool)

    def fit(self, durations: np.ndarray, event_observed: np.ndarray) -> "RegimeDurationSurvival":
        dur = np.asarray(durations, dtype=int)
        obs = np.asarray(event_observed, dtype=bool)
        ok = dur > 0
        dur = dur[ok]
        obs = obs[ok]
        self._n_episodes = int(len(dur))
        self._n_censored = int(np.sum(~obs))
        if len(dur) == 0:
            self._times = np.array([], dtype=int)
            self._survival = np.array([], dtype=float)
            self._hazard = np.array([], dtype=float)
            return self

        unique_t = np.sort(np.unique(dur))
        surv = np.ones(len(unique_t), dtype=float)
        haz = np.zeros(len(unique_t), dtype=float)
        s_cur = 1.0
        for idx, t in enumerate(unique_t):
            at_risk = int(np.sum(dur >= t))
            events = int(np.sum((dur == t) & obs))
            h_t = (events / at_risk) if at_risk > 0 else 0.0
            s_cur *= max(0.0, 1.0 - h_t)
            haz[idx] = h_t
            surv[idx] = s_cur

        self._times = unique_t
        self._survival = surv
        self._hazard = haz
        return self

    def survival_at(self, t: int) -> float:
        if len(self._times) == 0 or t <= 0:
            return 1.0
        pos = int(np.searchsorted(self._times, int(t), side="right")) - 1
        if pos < 0:
            return 1.0
        return float(self._survival[pos])

    def hazard_at(self, t: int) -> float:
        if len(self._times) == 0 or t <= 0:
            return 0.0
        pos = int(np.searchsorted(self._times, int(t), side="left"))
        if pos < len(self._times) and int(self._times[pos]) == int(t):
            return float(self._hazard[pos])
        return 0.0

    def summary(self) -> dict[str, Any]:
        median_dur: int | None = None
        if len(self._times) > 0:
            below = np.where(self._survival <= 0.5)[0]
            if len(below) > 0:
                median_dur = int(self._times[int(below[0])])
        return {
            "n_episodes": self._n_episodes,
            "n_censored": self._n_censored,
            "median_duration": median_dur,
            "s_at_5": round(self.survival_at(5), 6),
            "s_at_15": round(self.survival_at(15), 6),
            "s_at_30": round(self.survival_at(30), 6),
        }
