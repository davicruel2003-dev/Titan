"""Auditoria de referência de liquidação e guarda de sincronização/entradas (Ciclos 43-44).

Ciclo 43: audita se os preços e timestamps usados pelo TITAN são consistentes com
regras de entrada, expiração, fuso horário UTC e empates (WIN/LOSS/EMPATE),
explicitando o que é fato local comprovado versus o que exige recibo oficial da corretora.

Ciclo 44: guarda fail-closed contra entrada no meio do candle, atraso de feed,
candle incompleto, duplicado/conflitante, expiração incorreta, atualização fora
de ordem, reconexão e desalinhamento entre M1, M5 e M15.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any, Mapping, Sequence

TIMEFRAME_INTERVAL_MS: dict[str, int] = {
    "1m": 60_000,
    "5m": 300_000,
    "15m": 900_000,
}


def audit_settlement_reference(
    observations: Sequence[Mapping[str, Any]],
    *,
    payout_rate: float = 0.80,
) -> dict[str, Any]:
    """Audita integridade temporal e numérica de liquidações observadas (Ciclo 43)."""
    total = len(observations)
    settled = 0
    pending = 0
    wins = 0
    losses = 0
    ties = 0
    mid_candle_entries = 0
    unaligned_due_times = 0
    settlement_direction_mismatches = 0
    tie_rule_violations = 0
    negative_settlement_lags = 0
    entry_offsets_ms: list[int] = []
    settlement_lags_ms: list[int] = []
    by_timeframe: dict[str, dict[str, int]] = {}
    anomalies: list[dict[str, Any]] = []

    for obs in observations:
        tf = str(obs.get("timeframe") or "unknown")
        tf_ms = TIMEFRAME_INTERVAL_MS.get(tf)
        tf_stat = by_timeframe.setdefault(tf, {"total": 0, "settled": 0, "mid_candle": 0, "unaligned_due": 0})
        tf_stat["total"] += 1

        decided_ms = obs.get("decided_at_ms")
        bucket_ms = obs.get("bucket_ms")
        due_ms = obs.get("due_at_ms")
        settled_ms = obs.get("settled_at_ms")
        horizon = int(obs.get("horizon") or 1)

        if isinstance(decided_ms, int) and isinstance(bucket_ms, int):
            offset = decided_ms - bucket_ms
            entry_offsets_ms.append(offset)
            if offset > 0:
                mid_candle_entries += 1
                tf_stat["mid_candle"] += 1
                anomalies.append(
                    {
                        "id": obs.get("id"),
                        "symbol": obs.get("symbol"),
                        "timeframe": tf,
                        "kind": "MID_CANDLE_ENTRY",
                        "offset_ms": offset,
                    }
                )

        if isinstance(due_ms, int):
            if due_ms % 60_000 != 0 or (tf_ms is not None and isinstance(bucket_ms, int) and due_ms != bucket_ms + horizon * tf_ms):
                unaligned_due_times += 1
                tf_stat["unaligned_due"] += 1
                anomalies.append(
                    {
                        "id": obs.get("id"),
                        "symbol": obs.get("symbol"),
                        "timeframe": tf,
                        "kind": "UNALIGNED_DUE_TIMESTAMP",
                        "due_at_ms": due_ms,
                        "mod_60s_ms": due_ms % 60_000,
                    }
                )

        res = obs.get("result")
        if res is None:
            pending += 1
            continue
        settled += 1
        tf_stat["settled"] += 1
        res_u = str(res).upper()
        if res_u == "WIN":
            wins += 1
        elif res_u == "LOSS":
            losses += 1
        elif res_u in ("EMPATE", "TIE"):
            ties += 1

        if isinstance(settled_ms, int) and isinstance(due_ms, int):
            lag = settled_ms - due_ms
            settlement_lags_ms.append(lag)
            if lag < 0:
                negative_settlement_lags += 1

        entry_c = obs.get("entry_close")
        exit_c = obs.get("exit_close")
        direction = str(obs.get("direction") or "").upper()
        if entry_c is not None and exit_c is not None and direction in ("COMPRA", "VENDA"):
            ec = float(entry_c)
            xc = float(exit_c)
            if xc == ec:
                if res_u not in ("EMPATE", "TIE") or float(obs.get("hypothetical_pnl") or 0.0) != 0.0:
                    tie_rule_violations += 1
            else:
                won = (direction == "COMPRA" and xc > ec) or (direction == "VENDA" and xc < ec)
                expected = "WIN" if won else "LOSS"
                if res_u != expected:
                    settlement_direction_mismatches += 1

    return {
        "total_observations": total,
        "settled_count": settled,
        "pending_count": pending,
        "wins": wins,
        "losses": losses,
        "ties": ties,
        "mid_candle_entries": mid_candle_entries,
        "unaligned_due_times": unaligned_due_times,
        "settlement_direction_mismatches": settlement_direction_mismatches,
        "tie_rule_violations": tie_rule_violations,
        "negative_settlement_lags": negative_settlement_lags,
        "entry_offset_ms_stats": {
            "min": min(entry_offsets_ms) if entry_offsets_ms else None,
            "max": max(entry_offsets_ms) if entry_offsets_ms else None,
            "mean": round(sum(entry_offsets_ms) / len(entry_offsets_ms), 1) if entry_offsets_ms else None,
        },
        "settlement_lag_ms_stats": {
            "min": min(settlement_lags_ms) if settlement_lags_ms else None,
            "max": max(settlement_lags_ms) if settlement_lags_ms else None,
            "mean": round(sum(settlement_lags_ms) / len(settlement_lags_ms), 1) if settlement_lags_ms else None,
        },
        "by_timeframe": by_timeframe,
        "assumed_payout_rate": payout_rate,
        "timezone_standard": "UTC_EPOCH_MS",
        "broker_settlement_receipt_verified": False,
        "broker_vs_display_price_note": (
            "Auditoria local confirma coerência interna entre entry_close, exit_close e "
            "resultado WIN/LOSS/EMPATE, mas NÃO comprova identidade com o preço oficial "
            "de liquidação da XGlobal sem recibo autenticado da corretora."
        ),
        "sample_anomalies": anomalies[:10],
    }


@dataclass
class _SymbolTfState:
    last_open_ms: int | None = None
    seen_candles: dict[int, tuple[float, float, float, float]] = field(default_factory=dict)
    contiguous_count: int = 0
    reconnect_quarantine: bool = False


class CandleSyncGuard:
    """Validador fail-closed para ingestão de candles e sincronização de entrada (Ciclo 44)."""

    def __init__(
        self,
        *,
        max_feed_delay_ms: int = 5_000,
        max_entry_offset_ms: int = 2_000,
        min_contiguous_after_reconnect: int = 3,
    ) -> None:
        self.max_feed_delay_ms = int(max_feed_delay_ms)
        self.max_entry_offset_ms = int(max_entry_offset_ms)
        self.min_contiguous_after_reconnect = int(min_contiguous_after_reconnect)
        self._states: dict[tuple[str, str], _SymbolTfState] = {}

    def _state(self, symbol: str, timeframe: str) -> _SymbolTfState:
        return self._states.setdefault((symbol, timeframe), _SymbolTfState())

    def notify_reconnect(self, symbol: str, timeframe: str | None = None) -> None:
        """Aciona quarentena pós-reconexão até restaurar continuidade de candles."""
        tfs = [timeframe] if timeframe else list(TIMEFRAME_INTERVAL_MS.keys())
        for tf in tfs:
            st = self._state(symbol, tf)
            st.contiguous_count = 0
            st.reconnect_quarantine = True

    def ingest_candle(
        self,
        *,
        symbol: str,
        timeframe: str,
        open_time_ms: int,
        o: float,
        h: float,
        l: float,
        c: float,
        is_closed: bool,
        received_at_ms: int,
    ) -> dict[str, Any]:
        """Valida candle fechado contra incompletude, atraso, duplicação, ordem e lacunas."""
        if timeframe not in TIMEFRAME_INTERVAL_MS:
            return {"accepted": False, "reason": "UNSUPPORTED_TIMEFRAME"}
        interval_ms = TIMEFRAME_INTERVAL_MS[timeframe]

        if is_closed is not True:
            return {"accepted": False, "reason": "INCOMPLETE_CANDLE"}

        for val in (open_time_ms, received_at_ms):
            if isinstance(val, bool) or not isinstance(val, int) or val < 0:
                return {"accepted": False, "reason": "INVALID_TIMESTAMP"}

        if open_time_ms % interval_ms != 0:
            return {"accepted": False, "reason": "MISALIGNED_TIMEFRAME_BOUNDARY"}

        ohlc = (o, h, l, c)
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)) or float(v) <= 0 for v in ohlc):
            return {"accepted": False, "reason": "INVALID_OHLC_VALUES"}
        of, hf, lf, cf = (float(o), float(h), float(l), float(c))
        if hf < max(of, cf, lf) or lf > min(of, cf, hf):
            return {"accepted": False, "reason": "INCONSISTENT_OHLC_RANGE"}

        close_time_ms = open_time_ms + interval_ms
        feed_delay_ms = received_at_ms - close_time_ms
        if feed_delay_ms < -2_000:
            return {"accepted": False, "reason": "FUTURE_CANDLE_TIMESTAMP", "feed_delay_ms": feed_delay_ms}
        if feed_delay_ms > self.max_feed_delay_ms:
            return {"accepted": False, "reason": "FEED_DELAY_EXCEEDED", "feed_delay_ms": feed_delay_ms}

        st = self._state(symbol, timeframe)
        if open_time_ms in st.seen_candles:
            prev_ohlc = st.seen_candles[open_time_ms]
            if prev_ohlc == (of, hf, lf, cf):
                return {"accepted": False, "reason": "DUPLICATE_CANDLE"}
            return {"accepted": False, "reason": "CONFLICTING_DUPLICATE_CANDLE"}

        if st.last_open_ms is not None:
            if open_time_ms < st.last_open_ms:
                return {"accepted": False, "reason": "OUT_OF_ORDER_UPDATE"}
            if open_time_ms > st.last_open_ms + interval_ms:
                gap_bars = (open_time_ms - st.last_open_ms) // interval_ms - 1
                st.contiguous_count = 1
                st.reconnect_quarantine = True
                st.seen_candles[open_time_ms] = (of, hf, lf, cf)
                st.last_open_ms = open_time_ms
                return {
                    "accepted": False,
                    "reason": "CANDLE_GAP_DETECTED",
                    "gap_bars": gap_bars,
                }
            st.contiguous_count += 1
        else:
            st.contiguous_count = 1

        st.seen_candles[open_time_ms] = (of, hf, lf, cf)
        st.last_open_ms = open_time_ms

        if st.reconnect_quarantine:
            if st.contiguous_count < self.min_contiguous_after_reconnect:
                return {
                    "accepted": False,
                    "reason": "POST_RECONNECT_WARMUP",
                    "contiguous_count": st.contiguous_count,
                    "required": self.min_contiguous_after_reconnect,
                }
            st.reconnect_quarantine = False

        return {
            "accepted": True,
            "reason": "OK",
            "close_time_ms": close_time_ms,
            "feed_delay_ms": feed_delay_ms,
            "contiguous_count": st.contiguous_count,
        }

    def validate_entry_and_expiry(
        self,
        *,
        timeframe: str,
        candle_open_ms: int,
        decided_at_ms: int,
        due_at_ms: int,
        horizon: int = 1,
        candle_closed: bool = True,
    ) -> dict[str, Any]:
        """Valida sincronização de entrada (sem entrada no meio do candle) e expiração exata."""
        if timeframe not in TIMEFRAME_INTERVAL_MS:
            return {"valid": False, "reason": "UNSUPPORTED_TIMEFRAME"}
        interval_ms = TIMEFRAME_INTERVAL_MS[timeframe]

        if candle_closed is not True:
            return {"valid": False, "reason": "INCOMPLETE_CANDLE"}
        if isinstance(horizon, bool) or not isinstance(horizon, int) or horizon < 1:
            return {"valid": False, "reason": "INVALID_HORIZON"}
        for v in (candle_open_ms, decided_at_ms, due_at_ms):
            if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                return {"valid": False, "reason": "INVALID_TIMESTAMP"}
        if candle_open_ms % interval_ms != 0:
            return {"valid": False, "reason": "MISALIGNED_CANDLE_OPEN"}

        candle_close_ms = candle_open_ms + interval_ms
        entry_offset_ms = decided_at_ms - candle_close_ms
        if entry_offset_ms < 0:
            return {
                "valid": False,
                "reason": "MID_CANDLE_ENTRY_BEFORE_CLOSE",
                "entry_offset_ms": entry_offset_ms,
            }
        if entry_offset_ms > self.max_entry_offset_ms:
            return {
                "valid": False,
                "reason": "LATE_MID_CANDLE_ENTRY",
                "entry_offset_ms": entry_offset_ms,
            }

        expected_due_ms = candle_close_ms + horizon * interval_ms
        if due_at_ms != expected_due_ms:
            return {
                "valid": False,
                "reason": "WRONG_EXPIRY_ALIGNMENT",
                "expected_due_at_ms": expected_due_ms,
                "actual_due_at_ms": due_at_ms,
            }

        return {
            "valid": True,
            "reason": "OK",
            "candle_close_ms": candle_close_ms,
            "entry_offset_ms": entry_offset_ms,
            "due_at_ms": due_at_ms,
        }


# =============================================================================
# Cycles 71-72: Feed vs Candle vs Settlement Divergence Auditor
# =============================================================================

@dataclass(frozen=True)
class SettlementDivergenceRecord:
    symbol: str
    timeframe: str
    event_time_ms: int
    candle_open_ms: int
    candle_close_ms: int
    decided_at_ms: int
    due_at_ms: int
    settled_at_ms: int | None
    observed_feed_price: float | None
    closed_candle_close: float | None
    theoretical_entry_price: float | None
    expiry_price: float | None
    recorded_outcome: str | None
    broker_receipt_outcome: str | None
    entry_offset_ms: int
    settlement_delay_ms: int | None
    feed_vs_candle_diff: float | None
    feed_vs_candle_bps: float | None
    divergence_direction: str
    audit_category: str
    broker_receipt_status: str
    ohlcv_equals_contractual_settlement_assumed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "event_time_ms": self.event_time_ms,
            "candle_open_ms": self.candle_open_ms,
            "candle_close_ms": self.candle_close_ms,
            "decided_at_ms": self.decided_at_ms,
            "due_at_ms": self.due_at_ms,
            "settled_at_ms": self.settled_at_ms,
            "observed_feed_price": self.observed_feed_price,
            "closed_candle_close": self.closed_candle_close,
            "theoretical_entry_price": self.theoretical_entry_price,
            "expiry_price": self.expiry_price,
            "recorded_outcome": self.recorded_outcome,
            "broker_receipt_outcome": self.broker_receipt_outcome,
            "entry_offset_ms": self.entry_offset_ms,
            "settlement_delay_ms": self.settlement_delay_ms,
            "feed_vs_candle_diff": self.feed_vs_candle_diff,
            "feed_vs_candle_bps": self.feed_vs_candle_bps,
            "divergence_direction": self.divergence_direction,
            "audit_category": self.audit_category,
            "broker_receipt_status": self.broker_receipt_status,
            "ohlcv_equals_contractual_settlement_assumed": False,
        }


class SettlementDivergenceAuditor:
    """Audita divergências entre feed, candle fechado, entrada teórica, expiração e comprovante.

    Regras obrigatórias (Ciclos 71-72):
    - Preserva todos os timestamps originais de cada evento.
    - Nunca presume que o fechamento OHLCV equivale à liquidação contratual.
    - Sinaliza explicitamente BROKER_RECEIPT_MISSING quando não há comprovante verificável.
    - Distingue erro de sincronização, erro de classificação, divergência de preço e ausência de comprovante.
    """

    def __init__(self, *, max_entry_offset_ms: int = 2_000, price_divergence_bps_threshold: float = 0.5) -> None:
        self.max_entry_offset_ms = int(max_entry_offset_ms)
        self.price_divergence_bps_threshold = float(price_divergence_bps_threshold)

    def audit_record(
        self,
        *,
        symbol: str,
        timeframe: str,
        candle_open_ms: int,
        decided_at_ms: int,
        due_at_ms: int,
        settled_at_ms: int | None = None,
        observed_feed_price: float | None = None,
        closed_candle_close: float | None = None,
        theoretical_entry_price: float | None = None,
        expiry_price: float | None = None,
        recorded_outcome: str | None = None,
        broker_receipt_outcome: str | None = None,
        direction: str | None = None,
        horizon: int = 1,
    ) -> SettlementDivergenceRecord:
        interval_ms = TIMEFRAME_INTERVAL_MS.get(timeframe, 60_000)
        candle_close_ms = int(candle_open_ms) + interval_ms
        entry_offset_ms = int(decided_at_ms) - candle_close_ms
        expected_due_ms = candle_close_ms + int(horizon) * interval_ms
        settlement_delay_ms = (
            int(settled_at_ms) - int(due_at_ms)
            if settled_at_ms is not None
            else None
        )

        # Price divergence between observed feed/entry and closed candle close
        ref_feed = observed_feed_price if observed_feed_price is not None else theoretical_entry_price
        feed_vs_candle_diff: float | None = None
        feed_vs_candle_bps: float | None = None
        div_dir = "UNKNOWN"
        if ref_feed is not None and closed_candle_close is not None and math.isfinite(ref_feed) and math.isfinite(closed_candle_close):
            feed_vs_candle_diff = float(ref_feed - closed_candle_close)
            denom = abs(float(closed_candle_close))
            feed_vs_candle_bps = (feed_vs_candle_diff / denom) * 10_000.0 if denom > 0 else 0.0
            if abs(feed_vs_candle_bps) < 1e-9:
                div_dir = "ZERO"
            elif feed_vs_candle_diff > 0:
                div_dir = "FEED_ABOVE_CANDLE"
            else:
                div_dir = "FEED_BELOW_CANDLE"

        # Broker receipt verification (never assume OHLCV close == broker settlement)
        has_receipt = broker_receipt_outcome is not None and str(broker_receipt_outcome).strip() != ""
        broker_receipt_status = "VERIFIED_RECEIPT" if has_receipt else "BROKER_RECEIPT_MISSING"

        # Distinguish sync error vs classification error vs price divergence vs missing receipt
        sync_error = (
            entry_offset_ms < 0
            or entry_offset_ms > self.max_entry_offset_ms
            or int(due_at_ms) != expected_due_ms
            or int(candle_open_ms) % interval_ms != 0
        )

        receipt_mismatch = (
            has_receipt
            and recorded_outcome is not None
            and str(broker_receipt_outcome).upper() != str(recorded_outcome).upper()
        )

        if sync_error:
            audit_cat = "SYNC_ERROR"
        elif receipt_mismatch:
            audit_cat = "RECEIPT_OUTCOME_MISMATCH"
        elif feed_vs_candle_bps is not None and abs(feed_vs_candle_bps) > self.price_divergence_bps_threshold:
            audit_cat = "FEED_CANDLE_PRICE_DIVERGENCE"
        elif str(recorded_outcome or "").upper() == "LOSS":
            audit_cat = "CLASSIFICATION_ERROR_NO_RECEIPT" if not has_receipt else "CLASSIFICATION_ERROR_VERIFIED"
        elif not has_receipt:
            audit_cat = "BROKER_RECEIPT_MISSING"
        else:
            audit_cat = "OK_VERIFIED"

        return SettlementDivergenceRecord(
            symbol=str(symbol),
            timeframe=str(timeframe),
            event_time_ms=int(candle_close_ms),
            candle_open_ms=int(candle_open_ms),
            candle_close_ms=int(candle_close_ms),
            decided_at_ms=int(decided_at_ms),
            due_at_ms=int(due_at_ms),
            settled_at_ms=int(settled_at_ms) if settled_at_ms is not None else None,
            observed_feed_price=float(observed_feed_price) if observed_feed_price is not None else None,
            closed_candle_close=float(closed_candle_close) if closed_candle_close is not None else None,
            theoretical_entry_price=float(theoretical_entry_price) if theoretical_entry_price is not None else None,
            expiry_price=float(expiry_price) if expiry_price is not None else None,
            recorded_outcome=str(recorded_outcome) if recorded_outcome is not None else None,
            broker_receipt_outcome=str(broker_receipt_outcome) if has_receipt else None,
            entry_offset_ms=entry_offset_ms,
            settlement_delay_ms=settlement_delay_ms,
            feed_vs_candle_diff=feed_vs_candle_diff,
            feed_vs_candle_bps=feed_vs_candle_bps,
            divergence_direction=div_dir,
            audit_category=audit_cat,
            broker_receipt_status=broker_receipt_status,
            ohlcv_equals_contractual_settlement_assumed=False,
        )

    def summarize(
        self,
        records: list[SettlementDivergenceRecord],
        *,
        cycle53_fix_cutoff_ms: int | None = None,
    ) -> dict[str, Any]:
        by_category: dict[str, int] = {}
        by_asset: dict[str, dict[str, Any]] = {}
        by_tf: dict[str, dict[str, Any]] = {}
        loss_total = 0
        loss_sync_error = 0
        loss_sync_pre_cycle53 = 0
        receipt_missing = 0

        for r in records:
            by_category[r.audit_category] = by_category.get(r.audit_category, 0) + 1
            if r.broker_receipt_status == "BROKER_RECEIPT_MISSING":
                receipt_missing += 1
            if str(r.recorded_outcome or "").upper() == "LOSS":
                loss_total += 1
                if r.audit_category == "SYNC_ERROR":
                    loss_sync_error += 1
                    if cycle53_fix_cutoff_ms is None or r.decided_at_ms < cycle53_fix_cutoff_ms:
                        loss_sync_pre_cycle53 += 1

            for bucket_map, key in ((by_asset, r.symbol), (by_tf, r.timeframe)):
                b = bucket_map.setdefault(
                    key,
                    {
                        "n": 0,
                        "sync_errors": 0,
                        "receipt_missing": 0,
                        "abs_entry_offset_ms_sum": 0,
                        "bps_values": [],
                        "direction_counts": {},
                    },
                )
                b["n"] += 1
                if r.audit_category == "SYNC_ERROR":
                    b["sync_errors"] += 1
                if r.broker_receipt_status == "BROKER_RECEIPT_MISSING":
                    b["receipt_missing"] += 1
                b["abs_entry_offset_ms_sum"] += abs(r.entry_offset_ms)
                if r.feed_vs_candle_bps is not None:
                    b["bps_values"].append(r.feed_vs_candle_bps)
                b["direction_counts"][r.divergence_direction] = (
                    b["direction_counts"].get(r.divergence_direction, 0) + 1
                )

        def _finalize_group(gmap: dict[str, dict[str, Any]]) -> dict[str, Any]:
            out: dict[str, Any] = {}
            for k, v in sorted(gmap.items()):
                n = v["n"]
                bps = v["bps_values"]
                out[k] = {
                    "n": n,
                    "sync_errors": v["sync_errors"],
                    "sync_error_rate": round(v["sync_errors"] / n, 6) if n else 0.0,
                    "receipt_missing": v["receipt_missing"],
                    "mean_abs_entry_offset_ms": round(v["abs_entry_offset_ms_sum"] / n, 2) if n else 0.0,
                    "mean_abs_divergence_bps": round(sum(abs(x) for x in bps) / len(bps), 4) if bps else None,
                    "direction_counts": v["direction_counts"],
                }
            return out

        return {
            "total_records": len(records),
            "by_category": by_category,
            "broker_receipt_missing_count": receipt_missing,
            "broker_receipt_missing_rate": round(receipt_missing / len(records), 6) if records else 0.0,
            "loss_total": loss_total,
            "loss_sync_error_count": loss_sync_error,
            "loss_sync_pre_cycle53_count": loss_sync_pre_cycle53,
            "all_sync_losses_pre_cycle53": (loss_sync_error > 0 and loss_sync_pre_cycle53 == loss_sync_error),
            "ohlcv_assumed_equal_contractual_settlement": False,
            "by_asset": _finalize_group(by_asset),
            "by_timeframe": _finalize_group(by_tf),
        }
