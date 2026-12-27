"""Frente W — Integridade do BookTicker, Sincronização OHLCV × L1 e Expansão Histórica Offline.

Módulo de engenharia de dados, validação causal e auditoria independente para o TITAN VISION AI.
Corrige as falhas identificadas na Frente V no parser de bookTicker:
  1. Ordenação temporal determinística por (tx_ts, update_id, ev_ts, raw_row_index)
  2. Deduplicação exata e auditável de eventos
  3. Contagem real de ticks L1 observados por barra (book_bar_tick_count, book_update_count)
  4. Bloqueio total de carry-forward silencioso (bid/ask/mid/spread_bps permanecem NaN quando b_cnt == 0)
  5. Estados explícitos OBSERVED / STALE / MISSING / INVALID e política temporal OHLCV × L1
  6. Expansão histórica offline, pública e gratuita de CRYPTO_FUTURES (Binance Vision UM Futures)
     respeitando estritamente DEV_CUTOFF_MS e preservando o holdout congelado intacto.

Não cria estratégias, não adiciona indicadores, não altera R1-R5 nem o contrato operacional,
não acessa o holdout congelado e preserva DECISION = AGUARDAR.
"""

from __future__ import annotations

import array
import csv
import hashlib
import io
import json
import math
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import numpy as np

from app.front_g_independent_edge_and_loss import PROTECTED_FILES_SHA256
from app.front_h_microstructure_orderflow import (
    DATA_CLASS_ORDER_BOOK,
    DATA_CLASS_TRADES,
    DATA_PROVENANCE_REAL_PUBLIC,
    MARKET_CRYPTO_FUTURES,
    MARKET_CRYPTO_SPOT,
    MARKET_FX_SPOT,
    MARKET_XGLOBAL_OTC,
    normalize_timestamp_ms,
    validate_market_isolation,
)
from app.front_t_incremental_predictive_audit import (
    BINANCE_FUTURES_TAKER_ROUNDTRIP_BPS,
    DEV_CUTOFF_MS,
    SUPPORTED_DOMAINS,
    aggregate_ohlcv_causal,
    extract_all_causal_features,
    moving_block_bootstrap_ci,
)
from app.front_u_economic_opportunity_horizon_audit import (
    BINANCE_FUTURES_TAKER_SENSITIVITY_ROUNDTRIP_BPS,
    HORIZONS_MINUTES,
    compute_horizon_magnitude_and_excursion,
)

EPS: float = 1e-12
DEFAULT_BAR_STEP_MS: int = 60_000
DEFAULT_MAX_STALENESS_MS: int = 60_000

# ---------------------------------------------------------------------------
# Travas invioláveis da Frente W
# ---------------------------------------------------------------------------
FRONT_W_LOCK_STATE: dict[str, Any] = {
    "XGLOBAL_DEPENDENCY_ENABLED": False,
    "PAID_MANDATORY_DEPENDENCY": False,
    "REAL_ORDERS": 0,
    "LIVE_EXECUTION": "DISABLED",
    "LIVE_COLLECTION_ENABLED": False,
    "LIVE_BROKER_CONNECTION_ENABLED": False,
    "HOLDOUT": "FROZEN_AND_UNTOUCHED",
    "SYNTHETIC_DATA": "PROHIBITED",
    "MARTINGALE": "1.0x_HARD_BLOCKED",
    "predictive_influence_authorized": False,
    "can_override_operational_contract": False,
    "can_change_decision_from_aguardar": False,
    "DECISION": "AGUARDAR",
}

VALID_BOOK_QUALITY_STATUSES: tuple[str, ...] = (
    "OBSERVED",
    "STALE",
    "MISSING",
    "INVALID",
)

VALID_SYNC_STATES: tuple[str, ...] = (
    "L1_IN_BAR",
    "L1_PRIOR_STALE",
    "L1_MISSING",
    "L1_INVALID",
    "L1_FUTURE_REJECTED",
)

COST_TAXONOMY_FRONT_W: dict[str, dict[str, str]] = {
    "documented_exchange_fees": {
        "classification": "KNOWN",
        "detail": "Tabela pública Binance UM Futures VIP0 taker: 8,0 bps RT (2024) / 10,0 bps RT (atual).",
    },
    "l1_valid_spread_bps": {
        "classification": "OBSERVED",
        "detail": "Spread L1 calculado exclusivamente sobre barras com book_quality_status == OBSERVED e l1_usable_for_cost_analysis == True.",
    },
    "official_funding_rate_bps": {
        "classification": "OBSERVED",
        "detail": "Funding rate oficial histórico da Binance Vision UM Futures com timestamp verificável (a cada 8h).",
    },
    "unobserved_funding_rate_bps": {
        "classification": "ESTIMATED",
        "detail": "Classificado como ESTIMATED quando não houver arquivo oficial de fundingRate para o período/ativo.",
    },
    "slippage_bps": {
        "classification": "UNKNOWN",
        "detail": "Sem fills reais autorizados; NUNCA convertido em zero.",
    },
    "sub_bar_latency_ms": {
        "classification": "UNKNOWN",
        "detail": "Latência fim-a-fim de execução não mensurada; NUNCA convertida em zero.",
    },
    "market_impact_bps": {
        "classification": "UNKNOWN",
        "detail": "Sem profundidade L2+ histórica verificável nem fills reais; NUNCA convertido em zero.",
    },
}

# Catálogo dos 6 datasets pré-holdout originais das Frentes H-U (arquivos brutos imutáveis)
PRE_HOLDOUT_RAW_SPECS: tuple[dict[str, Any], ...] = (
    {
        "dataset_id": "fut_btcusdt_book_2024_01",
        "symbol": "BTCUSDT",
        "period_label": "PERIOD_A_2024_01",
        "raw_dir": "/workspace/gb107-front-h-data/binance_futures_um_book",
        "old_npz": "/workspace/gb107-front-h-data/processed/fut_btcusdt_book_2024.npz",
        "old_meta": "/workspace/gb107-front-h-data/processed/fut_btcusdt_book_2024.json",
        "dates": ["2024-01-01", "2024-01-02", "2024-01-03"],
    },
    {
        "dataset_id": "fut_ethusdt_book_2024_01",
        "symbol": "ETHUSDT",
        "period_label": "PERIOD_A_2024_01",
        "raw_dir": "/workspace/gb108-front-i-data/raw/um_2024_01",
        "old_npz": "/workspace/gb108-front-i-data/processed/fut_ethusdt_book_2024_01.npz",
        "old_meta": "/workspace/gb108-front-i-data/processed/fut_ethusdt_book_2024_01.json",
        "dates": ["2024-01-01", "2024-01-02", "2024-01-03"],
    },
    {
        "dataset_id": "fut_solusdt_book_2024_01",
        "symbol": "SOLUSDT",
        "period_label": "PERIOD_A_2024_01",
        "raw_dir": "/workspace/gb108-front-i-data/raw/um_2024_01",
        "old_npz": "/workspace/gb108-front-i-data/processed/fut_solusdt_book_2024_01.npz",
        "old_meta": "/workspace/gb108-front-i-data/processed/fut_solusdt_book_2024_01.json",
        "dates": ["2024-01-01", "2024-01-02", "2024-01-03"],
    },
    {
        "dataset_id": "fut_btcusdt_book_2024_03",
        "symbol": "BTCUSDT",
        "period_label": "PERIOD_B_2024_03",
        "raw_dir": "/workspace/gb108-front-i-data/raw/um_2024_03",
        "old_npz": "/workspace/gb108-front-i-data/processed/fut_btcusdt_book_2024_03.npz",
        "old_meta": "/workspace/gb108-front-i-data/processed/fut_btcusdt_book_2024_03.json",
        "dates": ["2024-03-01", "2024-03-02"],
    },
    {
        "dataset_id": "fut_ethusdt_book_2024_03",
        "symbol": "ETHUSDT",
        "period_label": "PERIOD_B_2024_03",
        "raw_dir": "/workspace/gb108-front-i-data/raw/um_2024_03",
        "old_npz": "/workspace/gb108-front-i-data/processed/fut_ethusdt_book_2024_03.npz",
        "old_meta": "/workspace/gb108-front-i-data/processed/fut_ethusdt_book_2024_03.json",
        "dates": ["2024-03-01", "2024-03-02"],
    },
    {
        "dataset_id": "fut_solusdt_book_2024_03",
        "symbol": "SOLUSDT",
        "period_label": "PERIOD_B_2024_03",
        "raw_dir": "/workspace/gb108-front-i-data/raw/um_2024_03",
        "old_npz": "/workspace/gb108-front-i-data/processed/fut_solusdt_book_2024_03.npz",
        "old_meta": "/workspace/gb108-front-i-data/processed/fut_solusdt_book_2024_03.json",
        "dates": ["2024-03-01", "2024-03-02"],
    },
)


# ---------------------------------------------------------------------------
# Utilitários de hash, governança e determinismo
# ---------------------------------------------------------------------------
def sha256_file(path: str | Path) -> str:
    """Calcula SHA-256 de arquivo em streaming binário (nunca interpreta conteúdo)."""
    p = Path(path)
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_protected_files_integrity(repo_root: str | Path) -> dict[str, Any]:
    """Verifica que os 5 arquivos protegidos permanecem idênticos aos hashes canônicos."""
    root = Path(repo_root)
    checks: dict[str, dict[str, Any]] = {}
    all_ok = True
    for label, expected in PROTECTED_FILES_SHA256.items():
        p = Path(label) if label.startswith("/") else root / label
        if not p.exists():
            checks[label] = {"expected": expected, "actual": None, "match": False, "exists": False}
            all_ok = False
        else:
            actual = sha256_file(p)
            match = actual == expected
            checks[label] = {"expected": expected, "actual": actual, "match": match, "exists": True}
            if not match:
                all_ok = False
    return {"all_match": all_ok, "files": checks}


def compute_arrays_deterministic_sha256(arrays: Mapping[str, np.ndarray]) -> str:
    """Calcula SHA-256 determinístico sobre um dicionário de arrays NumPy."""
    h = hashlib.sha256()
    for key in sorted(arrays.keys()):
        arr = np.asarray(arrays[key])
        h.update(key.encode("utf-8"))
        h.update(b"|")
        h.update(str(arr.dtype).encode("utf-8"))
        h.update(b"|")
        h.update(str(arr.shape).encode("utf-8"))
        h.update(b"|")
        if arr.dtype.kind in ("U", "S", "O"):
            h.update("\x1f".join(str(x) for x in arr.tolist()).encode("utf-8"))
        else:
            # Canonicaliza -0.0 e NaN payloads para hash 100% reprodutível
            if arr.dtype.kind == "f":
                clean = np.where(np.isnan(arr), np.nan, np.where(arr == 0.0, 0.0, arr))
                h.update(np.ascontiguousarray(clean).tobytes())
            else:
                h.update(np.ascontiguousarray(arr).tobytes())
        h.update(b"\n")
    return h.hexdigest()


# ---------------------------------------------------------------------------
# Núcleo de validação, ordenação temporal e sincronização OHLCV × L1
# ---------------------------------------------------------------------------
def _parse_int_strict(raw: Any) -> int | None:
    try:
        s = str(raw).strip()
        if not s:
            return None
        val = int(s)
        return val
    except (ValueError, TypeError):
        return None


def _parse_float_strict(raw: Any) -> float | None:
    try:
        val = float(raw)
        if not math.isfinite(val):
            return None
        return val
    except (ValueError, TypeError):
        return None


def aggregate_bookticker_events_to_bars(
    open_ts: np.ndarray,
    close_ts: np.ndarray,
    rows: Iterable[Sequence[Any]],
    *,
    bar_step_ms: int = DEFAULT_BAR_STEP_MS,
    max_staleness_ms: int = DEFAULT_MAX_STALENESS_MS,
    cutoff_ms: int | None = None,
    prior_state: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Valida, ordena cronologicamente, deduplica e agrega eventos bookTicker às barras OHLCV.

    Política temporal determinística e estritamente causal:
      - Ordenação: (tx_ts, update_id, ev_ts, raw_row_index) dentro de cada barra e entre barras.
        Nunca assume ordem cronológica do CSV bruto nem descarta eventos apenas por chegarem
        fora de ordem no arquivo.
      - Deduplicação exata: eventos idênticos em (update_id, tx_ts, ev_ts, bid, bid_qty, ask, ask_qty)
        são deduplicados auditavelmente preservando a primeira ocorrência determinística.
      - Causalidade estrita:
          * Um evento pertence à barra i se e somente se open_ts[i] <= tx_ts <= close_ts[i]
            E ev_ts <= close_ts[i].
          * Qualquer evento com tx_ts na barra i porém ev_ts > close_ts[i] é rejeitado como
            L1_FUTURE_REJECTED (nunca usado na barra i).
          * Se cutoff_ms for informado, qualquer evento com tx_ts >= cutoff_ms ou ev_ts >= cutoff_ms
            é bloqueado (POST_CUTOFF_REJECTED).
      - Bloqueio total de carry-forward silencioso:
          * Quando book_bar_tick_count[i] == 0, bid/ask/mid/spread_bps/mean_spread_bps/
            max_spread_bps/mean_liq_imb permanecem NaN (nunca copiados da barra anterior,
            nunca preenchidos com zero).
          * Estado marcado explicitamente como:
              - "OBSERVED" (sync_state = "L1_IN_BAR") se book_bar_tick_count[i] > 0 e
                effective_obs_lag_ms <= max_staleness_ms.
              - "STALE" (sync_state = "L1_PRIOR_STALE") se book_bar_tick_count[i] == 0 e existe
                observação histórica anterior válida, OU se book_bar_tick_count[i] > 0 mas
                effective_obs_lag_ms > max_staleness_ms.
              - "INVALID" (sync_state = "L1_INVALID") se book_bar_tick_count[i] == 0, houve eventos
                inválidos atribuíveis à barra e não existe observação anterior válida.
              - "MISSING" (sync_state = "L1_MISSING") se book_bar_tick_count[i] == 0 e não existe
                observação histórica anterior válida.
          * O último valor histórico conhecido é preservado exclusivamente nos campos
            last_known_bid, last_known_ask, last_known_mid, last_known_spread_bps,
            last_known_tx_ts e observation_age_ms para rastreabilidade.
    """
    open_ts_arr = np.asarray(open_ts, dtype=np.int64)
    close_ts_arr = np.asarray(close_ts, dtype=np.int64)
    n = len(open_ts_arr)
    if n == 0:
        raise ValueError("open_ts must contain at least one OHLCV bar.")
    if len(close_ts_arr) != n:
        raise ValueError("open_ts and close_ts must have identical length.")
    if max_staleness_ms < 0:
        raise ValueError("max_staleness_ms must be >= 0.")

    # Mapeamento O(1) de timestamp de abertura da barra para índice
    ts_to_idx: dict[int, int] = {int(open_ts_arr[i]): i for i in range(n)}
    min_open = int(open_ts_arr[0])
    max_close = int(close_ts_arr[-1])

    # Buckets compactos por barra usando array.array (8x menos RAM que tuplas Python)
    b_tx = [array.array("q") for _ in range(n)]
    b_uid = [array.array("q") for _ in range(n)]
    b_ev = [array.array("q") for _ in range(n)]
    b_raw = [array.array("q") for _ in range(n)]
    b_bp = [array.array("d") for _ in range(n)]
    b_bq = [array.array("d") for _ in range(n)]
    b_ap = [array.array("d") for _ in range(n)]
    b_aq = [array.array("d") for _ in range(n)]
    bar_invalid_counts = np.zeros(n, dtype=np.int64)
    bar_future_rejected_counts = np.zeros(n, dtype=np.int64)

    raw_row_count = 0
    header_rows_skipped = 0
    valid_in_window_raw = 0
    out_of_order_input_rows = 0
    out_of_window_count = 0
    post_cutoff_rejected_count = 0
    future_rejected_count = 0
    invalid_count = 0
    invalid_reasons: dict[str, int] = {}
    lat_sample: list[int] = []

    def _inc_invalid(reason: str, bar_idx: int = -1) -> None:
        nonlocal invalid_count
        invalid_count += 1
        invalid_reasons[reason] = invalid_reasons.get(reason, 0) + 1
        if 0 <= bar_idx < n:
            bar_invalid_counts[bar_idx] += 1

    last_raw_tx_ts = -1
    for raw_idx, row in enumerate(rows):
        if not row:
            continue
        first_cell = str(row[0]).strip()
        if not first_cell:
            continue
        # Ignora cabeçalho CSV padrão da Binance Vision ("update_id,best_bid_price,...")
        if first_cell.lower() == "update_id":
            header_rows_skipped += 1
            continue

        raw_row_count += 1
        if len(row) < 7:
            _inc_invalid("TRUNCATED_OR_MALFORMED")
            continue

        uid = _parse_int_strict(row[0])
        tx_ts_raw = _parse_int_strict(row[5])
        ev_ts_raw = _parse_int_strict(row[6])
        if uid is None or tx_ts_raw is None or ev_ts_raw is None or tx_ts_raw <= 0 or ev_ts_raw <= 0:
            _inc_invalid("INVALID_TIMESTAMP")
            continue

        tx_ts = normalize_timestamp_ms(tx_ts_raw)
        ev_ts = normalize_timestamp_ms(ev_ts_raw)

        if tx_ts < last_raw_tx_ts:
            out_of_order_input_rows += 1
        else:
            last_raw_tx_ts = tx_ts

        if cutoff_ms is not None and (tx_ts >= cutoff_ms or ev_ts >= cutoff_ms):
            post_cutoff_rejected_count += 1
            continue

        if tx_ts < min_open or tx_ts > max_close:
            out_of_window_count += 1
            continue

        bucket_ts = (tx_ts // bar_step_ms) * bar_step_ms
        idx = ts_to_idx.get(bucket_ts, -1)
        if idx < 0:
            out_of_window_count += 1
            continue

        # Validação rigorosa de preços e quantidades
        bp = _parse_float_strict(row[1])
        bq = _parse_float_strict(row[2])
        ap = _parse_float_strict(row[3])
        aq = _parse_float_strict(row[4])
        if bp is None or bq is None or ap is None or aq is None:
            _inc_invalid("NON_FINITE_VALUE", idx)
            continue
        if bp <= 0.0 or ap <= 0.0:
            _inc_invalid("NON_POSITIVE_PRICE", idx)
            continue
        if ap < bp:
            _inc_invalid("CROSSED_BOOK_BID_GT_ASK", idx)
            continue
        if bq < 0.0 or aq < 0.0:
            _inc_invalid("NEGATIVE_QTY", idx)
            continue

        # Rejeição estritamente causal de eventos posteriores ao fechamento da barra
        if tx_ts > int(close_ts_arr[idx]) or ev_ts > int(close_ts_arr[idx]):
            future_rejected_count += 1
            bar_future_rejected_counts[idx] += 1
            continue

        if raw_row_count % 500 == 0 and ev_ts >= tx_ts:
            lat_sample.append(ev_ts - tx_ts)

        valid_in_window_raw += 1
        b_tx[idx].append(tx_ts)
        b_uid[idx].append(uid)
        b_ev[idx].append(ev_ts)
        b_raw[idx].append(raw_idx)
        b_bp[idx].append(bp)
        b_bq[idx].append(bq)
        b_ap[idx].append(ap)
        b_aq[idx].append(aq)

    # Arrays de saída — nenhum campo atual é preenchido com zero ou carry-forward silencioso
    bid = np.full(n, np.nan, dtype=np.float64)
    ask = np.full(n, np.nan, dtype=np.float64)
    mid = np.full(n, np.nan, dtype=np.float64)
    bid_qty = np.full(n, np.nan, dtype=np.float64)
    ask_qty = np.full(n, np.nan, dtype=np.float64)
    spread_bps = np.full(n, np.nan, dtype=np.float64)
    mean_spread_bps = np.full(n, np.nan, dtype=np.float64)
    max_spread_bps = np.full(n, np.nan, dtype=np.float64)
    mean_liq_imb = np.full(n, np.nan, dtype=np.float64)
    ofi_book = np.zeros(n, dtype=np.float64)

    book_bar_tick_count = np.zeros(n, dtype=np.int64)
    book_update_count = np.zeros(n, dtype=np.int64)
    first_book_tx_ts = np.full(n, -1, dtype=np.int64)
    last_book_tx_ts = np.full(n, -1, dtype=np.int64)
    book_missing = np.ones(n, dtype=bool)
    book_stale = np.zeros(n, dtype=bool)
    l1_usable_for_cost_analysis = np.zeros(n, dtype=bool)
    book_quality_status = np.full(n, "MISSING", dtype="<U16")
    sync_state = np.full(n, "L1_MISSING", dtype="<U24")

    # Campos explícitos de rastreabilidade histórica (NUNCA confundidos com observação atual)
    last_known_bid = np.full(n, np.nan, dtype=np.float64)
    last_known_ask = np.full(n, np.nan, dtype=np.float64)
    last_known_mid = np.full(n, np.nan, dtype=np.float64)
    last_known_spread_bps = np.full(n, np.nan, dtype=np.float64)
    last_known_tx_ts = np.full(n, -1, dtype=np.int64)
    observation_age_ms = np.full(n, np.nan, dtype=np.float64)
    bar_close_minus_first_tx_ms = np.full(n, np.nan, dtype=np.float64)
    bar_close_minus_last_tx_ms = np.full(n, np.nan, dtype=np.float64)
    effective_obs_lag_ms = np.full(n, np.nan, dtype=np.float64)

    duplicate_exact_count = 0
    duplicate_update_id_count = 0
    sorted_event_count = 0

    # Estado histórico estritamente causal (atualizado somente com barras anteriores ou atuais válidas)
    ps = prior_state or {}
    prev_b = float(ps.get("prev_b", np.nan))
    prev_bq = float(ps.get("prev_bq", np.nan))
    prev_a = float(ps.get("prev_a", np.nan))
    prev_aq = float(ps.get("prev_aq", np.nan))
    hist_bid = float(ps.get("hist_bid", np.nan))
    hist_ask = float(ps.get("hist_ask", np.nan))
    hist_mid = float(ps.get("hist_mid", np.nan))
    hist_sp = float(ps.get("hist_sp", np.nan))
    hist_tx_ts = int(ps.get("hist_tx_ts", -1))

    for i in range(n):
        c_ts = int(close_ts_arr[i])
        k_len = len(b_tx[i])
        if k_len > 0:
            # 3.1 Ordenação temporal determinística via NumPy lexsort: (tx_ts, update_id, ev_ts, raw_row_index)
            tx_a = np.frombuffer(b_tx[i], dtype=np.int64)
            uid_a = np.frombuffer(b_uid[i], dtype=np.int64)
            ev_a = np.frombuffer(b_ev[i], dtype=np.int64)
            raw_a = np.frombuffer(b_raw[i], dtype=np.int64)
            bp_a = np.frombuffer(b_bp[i], dtype=np.float64)
            bq_a = np.frombuffer(b_bq[i], dtype=np.float64)
            ap_a = np.frombuffer(b_ap[i], dtype=np.float64)
            aq_a = np.frombuffer(b_aq[i], dtype=np.float64)

            if k_len > 1:
                order = np.lexsort((raw_a, ev_a, uid_a, tx_a))
                tx_s = tx_a[order]
                uid_s = uid_a[order]
                ev_s = ev_a[order]
                bp_s = bp_a[order]
                bq_s = bq_a[order]
                ap_s = ap_a[order]
                aq_s = aq_a[order]
            else:
                tx_s, uid_s, ev_s = tx_a, uid_a, ev_a
                bp_s, bq_s, ap_s, aq_s = bp_a, bq_a, ap_a, aq_a

            # Libera buffers da barra imediatamente
            b_tx[i] = array.array("q")
            b_uid[i] = array.array("q")
            b_ev[i] = array.array("q")
            b_raw[i] = array.array("q")
            b_bp[i] = array.array("d")
            b_bq[i] = array.array("d")
            b_ap[i] = array.array("d")
            b_aq[i] = array.array("d")

            # Deduplicação auditável de eventos exatos dentro da barra
            deduped: list[tuple[int, int, int, int, float, float, float, float]] = []
            seen_exact: set[tuple[int, int, int, float, float, float, float]] = set()
            seen_uids: set[int] = set()
            for j in range(k_len):
                u_j = int(uid_s[j])
                t_j = int(tx_s[j])
                e_j = int(ev_s[j])
                bp_j = float(bp_s[j])
                bq_j = float(bq_s[j])
                ap_j = float(ap_s[j])
                aq_j = float(aq_s[j])
                exact_key = (u_j, t_j, e_j, bp_j, bq_j, ap_j, aq_j)
                if exact_key in seen_exact:
                    duplicate_exact_count += 1
                    continue
                seen_exact.add(exact_key)
                if u_j in seen_uids:
                    duplicate_update_id_count += 1
                else:
                    seen_uids.add(u_j)
                deduped.append((t_j, u_j, e_j, j, bp_j, bq_j, ap_j, aq_j))

            cnt = len(deduped)
            sorted_event_count += cnt
            book_bar_tick_count[i] = cnt
            first_tx = deduped[0][0]
            last_tx = deduped[-1][0]
            first_book_tx_ts[i] = first_tx
            last_book_tx_ts[i] = last_tx

            sp_sum = 0.0
            sp_max = 0.0
            li_sum = 0.0
            upd_cnt = 0
            ofi_acc = 0.0

            for ev in deduped:
                bp, bq, ap, aq = ev[4], ev[5], ev[6], ev[7]
                m_val = 0.5 * (bp + ap)
                sp = 10_000.0 * (ap - bp) / max(m_val, EPS)
                li = (bq - aq) / max(bq + aq, EPS)
                sp_sum += sp
                if sp > sp_max:
                    sp_max = sp
                li_sum += li
                if np.isfinite(prev_b):
                    if bp != prev_b or bq != prev_bq or ap != prev_a or aq != prev_aq:
                        upd_cnt += 1
                    e_bid = bq if bp > prev_b else (bq - prev_bq if bp == prev_b else -prev_bq)
                    e_ask = -aq if ap > prev_a else (prev_aq - aq if ap == prev_a else prev_aq)
                    ofi_acc += (e_bid + e_ask)
                else:
                    upd_cnt += 1
                prev_b, prev_bq, prev_a, prev_aq = bp, bq, ap, aq

            last_ev = deduped[-1]
            lbp, lbq, lap, laq = last_ev[4], last_ev[5], last_ev[6], last_ev[7]
            lmid = 0.5 * (lbp + lap)
            lsp = 10_000.0 * (lap - lbp) / max(lmid, EPS)

            book_update_count[i] = upd_cnt
            bid[i] = lbp
            ask[i] = lap
            mid[i] = lmid
            bid_qty[i] = lbq
            ask_qty[i] = laq
            spread_bps[i] = lsp
            mean_spread_bps[i] = sp_sum / cnt
            max_spread_bps[i] = sp_max
            mean_liq_imb[i] = li_sum / cnt
            ofi_book[i] = ofi_acc

            lag_first = float(c_ts - first_tx)
            lag_last = float(c_ts - last_tx)
            bar_close_minus_first_tx_ms[i] = lag_first
            bar_close_minus_last_tx_ms[i] = lag_last
            effective_obs_lag_ms[i] = lag_last
            observation_age_ms[i] = lag_last

            # Atualiza histórico causal conhecido
            hist_bid, hist_ask, hist_mid, hist_sp, hist_tx_ts = lbp, lap, lmid, lsp, last_tx
            last_known_bid[i] = hist_bid
            last_known_ask[i] = hist_ask
            last_known_mid[i] = hist_mid
            last_known_spread_bps[i] = hist_sp
            last_known_tx_ts[i] = hist_tx_ts

            book_missing[i] = False
            if lag_last <= float(max_staleness_ms):
                book_stale[i] = False
                book_quality_status[i] = "OBSERVED"
                sync_state[i] = "L1_IN_BAR"
                l1_usable_for_cost_analysis[i] = True
            else:
                # Tolerância excedida mesmo com evento na barra -> bloqueia uso para análise de custo
                book_stale[i] = True
                book_quality_status[i] = "STALE"
                sync_state[i] = "L1_PRIOR_STALE"
                l1_usable_for_cost_analysis[i] = False
        else:
            # 3.3 ZERO carry-forward silencioso: bid/ask/mid/spread_bps permanecem NaN!
            book_bar_tick_count[i] = 0
            book_update_count[i] = 0
            book_missing[i] = True
            l1_usable_for_cost_analysis[i] = False

            if hist_tx_ts >= 0:
                book_stale[i] = True
                book_quality_status[i] = "STALE"
                sync_state[i] = "L1_PRIOR_STALE"
                last_known_bid[i] = hist_bid
                last_known_ask[i] = hist_ask
                last_known_mid[i] = hist_mid
                last_known_spread_bps[i] = hist_sp
                last_known_tx_ts[i] = hist_tx_ts
                age = float(c_ts - hist_tx_ts)
                observation_age_ms[i] = age
                effective_obs_lag_ms[i] = age
            elif bar_invalid_counts[i] > 0:
                book_stale[i] = False
                book_quality_status[i] = "INVALID"
                sync_state[i] = "L1_INVALID"
            elif bar_future_rejected_counts[i] > 0:
                book_stale[i] = False
                book_quality_status[i] = "MISSING"
                sync_state[i] = "L1_FUTURE_REJECTED"
            else:
                book_stale[i] = False
                book_quality_status[i] = "MISSING"
                sync_state[i] = "L1_MISSING"

    lat_arr = np.asarray(lat_sample, dtype=np.float64) if lat_sample else np.empty(0)
    arrays: dict[str, np.ndarray] = {
        "bid": bid,
        "ask": ask,
        "mid": mid,
        "bid_qty": bid_qty,
        "ask_qty": ask_qty,
        "spread_bps": spread_bps,
        "mean_spread_bps": mean_spread_bps,
        "max_spread_bps": max_spread_bps,
        "mean_liq_imb": mean_liq_imb,
        "ofi_book": ofi_book,
        "book_bar_tick_count": book_bar_tick_count,
        "book_update_count": book_update_count,
        "first_book_tx_ts": first_book_tx_ts,
        "last_book_tx_ts": last_book_tx_ts,
        "book_missing": book_missing,
        "book_stale": book_stale,
        "l1_usable_for_cost_analysis": l1_usable_for_cost_analysis,
        "book_quality_status": book_quality_status,
        "sync_state": sync_state,
        "last_known_bid": last_known_bid,
        "last_known_ask": last_known_ask,
        "last_known_mid": last_known_mid,
        "last_known_spread_bps": last_known_spread_bps,
        "last_known_tx_ts": last_known_tx_ts,
        "observation_age_ms": observation_age_ms,
        "bar_close_minus_first_tx_ms": bar_close_minus_first_tx_ms,
        "bar_close_minus_last_tx_ms": bar_close_minus_last_tx_ms,
        "effective_obs_lag_ms": effective_obs_lag_ms,
        "bar_invalid_event_count": bar_invalid_counts,
        "bar_future_rejected_count": bar_future_rejected_counts,
    }

    bars_observed = int(np.sum(book_quality_status == "OBSERVED"))
    bars_stale = int(np.sum(book_quality_status == "STALE"))
    bars_missing = int(np.sum(book_quality_status == "MISSING"))
    bars_invalid = int(np.sum(book_quality_status == "INVALID"))
    bars_usable = int(np.sum(l1_usable_for_cost_analysis))

    summary: dict[str, Any] = {
        "schema_version": "front_w_bookticker_v2",
        "ordering_key": "(tx_ts, update_id, ev_ts, raw_row_index)",
        "silent_carry_forward_blocked": True,
        "max_staleness_ms": int(max_staleness_ms),
        "n_bars": n,
        "raw_row_count": raw_row_count,
        "header_rows_skipped": header_rows_skipped,
        "valid_in_window_raw": valid_in_window_raw,
        "sorted_event_count": sorted_event_count,
        "duplicate_exact_count": duplicate_exact_count,
        "duplicate_update_id_count": duplicate_update_id_count,
        "out_of_order_input_rows": out_of_order_input_rows,
        "out_of_window_count": out_of_window_count,
        "post_cutoff_rejected_count": post_cutoff_rejected_count,
        "future_rejected_count": future_rejected_count,
        "invalid_count": invalid_count,
        "invalid_reasons": invalid_reasons,
        "bars_observed": bars_observed,
        "bars_stale": bars_stale,
        "bars_missing": bars_missing,
        "bars_invalid": bars_invalid,
        "bars_usable_for_cost": bars_usable,
        "book_latency_ms_p50": float(np.percentile(lat_arr, 50)) if lat_arr.size else None,
        "book_latency_ms_p95": float(np.percentile(lat_arr, 95)) if lat_arr.size else None,
        "book_latency_ms_p99": float(np.percentile(lat_arr, 99)) if lat_arr.size else None,
        "book_latency_ms_max": float(np.max(lat_arr)) if lat_arr.size else None,
        "output_sha256": compute_arrays_deterministic_sha256(arrays),
    }

    final_state = {
        "prev_b": prev_b,
        "prev_bq": prev_bq,
        "prev_a": prev_a,
        "prev_aq": prev_aq,
        "hist_bid": hist_bid,
        "hist_ask": hist_ask,
        "hist_mid": hist_mid,
        "hist_sp": hist_sp,
        "hist_tx_ts": hist_tx_ts,
    }
    return {"arrays": arrays, "summary": summary, "final_state": final_state}


def _iter_bookticker_zip_rows(zip_paths: Sequence[Path]) -> Iterable[list[str]]:
    """Itera linhas CSV de múltiplos arquivos ZIP de bookTicker sem modificar os brutos."""
    for bz in zip_paths:
        with zipfile.ZipFile(bz) as zf:
            name = zf.namelist()[0]
            with zf.open(name) as fh:
                reader = csv.reader(io.TextIOWrapper(fh, encoding="utf-8", errors="replace"))
                for row in reader:
                    yield row


def load_binance_vision_microstructure_dataset_v2(
    data_dir: str | Path,
    symbol: str,
    dates: Sequence[str],
    market: str = MARKET_CRYPTO_FUTURES,
    *,
    include_book_ticker: bool = True,
    max_staleness_ms: int = DEFAULT_MAX_STALENESS_MS,
    cutoff_ms: int = DEV_CUTOFF_MS,
) -> dict[str, Any]:
    """Reconstrói dataset M1 a partir de ZIPs públicos imutáveis com o parser determinístico da Frente W.

    Preserva todos os arquivos brutos imutáveis, registra SHA-256 de cada arquivo de origem,
    impõe separação estrita de domínio e cutoff (< DEV_CUTOFF_MS), ordena bookTicker por
    (tx_ts, update_id, ev_ts, raw_row_index) e bloqueia carry-forward silencioso.
    """
    validate_market_isolation(market, market, DATA_CLASS_TRADES, DATA_PROVENANCE_REAL_PUBLIC)
    if include_book_ticker:
        validate_market_isolation(market, market, DATA_CLASS_ORDER_BOOK, DATA_PROVENANCE_REAL_PUBLIC)

    base = Path(data_dir)
    source_files: list[dict[str, Any]] = []
    klines_rows: list[dict[str, Any]] = []
    kline_ts_seen: set[int] = set()
    kline_dups = 0
    kline_post_cutoff = 0

    for dt in dates:
        kz = base / f"{symbol}-1m-{dt}.zip"
        if not kz.exists():
            raise FileNotFoundError(f"Missing klines archive: {kz}")
        source_files.append({
            "kind": "klines_1m",
            "date": dt,
            "path": str(kz),
            "size_bytes": kz.stat().st_size,
            "sha256": sha256_file(kz),
        })
        with zipfile.ZipFile(kz) as zf:
            name = zf.namelist()[0]
            with zf.open(name) as fh:
                reader = csv.reader(io.TextIOWrapper(fh, encoding="utf-8"))
                for row in reader:
                    if not row or not row[0][0].isdigit():
                        continue
                    ots = normalize_timestamp_ms(int(row[0]))
                    cts = normalize_timestamp_ms(int(row[6]))
                    if ots >= cutoff_ms or cts >= cutoff_ms:
                        kline_post_cutoff += 1
                        continue
                    if ots in kline_ts_seen:
                        kline_dups += 1
                        continue
                    kline_ts_seen.add(ots)
                    klines_rows.append({
                        "open_ts": ots,
                        "close_ts": cts,
                        "open": float(row[1]),
                        "high": float(row[2]),
                        "low": float(row[3]),
                        "close": float(row[4]),
                        "volume": float(row[5]),
                    })

    if not klines_rows:
        raise ValueError(f"No pre-cutoff kline bars found for {symbol} {dates} (cutoff_ms={cutoff_ms}).")

    klines_rows.sort(key=lambda r: r["open_ts"])
    n = len(klines_rows)
    open_ts = np.array([r["open_ts"] for r in klines_rows], dtype=np.int64)
    close_ts = np.array([r["close_ts"] for r in klines_rows], dtype=np.int64)
    o = np.array([r["open"] for r in klines_rows], dtype=np.float64)
    h = np.array([r["high"] for r in klines_rows], dtype=np.float64)
    l = np.array([r["low"] for r in klines_rows], dtype=np.float64)
    c = np.array([r["close"] for r in klines_rows], dtype=np.float64)
    v = np.array([r["volume"] for r in klines_rows], dtype=np.float64)

    step_ms = DEFAULT_BAR_STEP_MS
    ts_to_idx = {int(open_ts[i]): i for i in range(n)}
    gaps = int(np.sum(np.diff(open_ts) != step_ms))

    # aggTrades (streaming causal idêntico ao contrato existente)
    buy_vol = np.zeros(n, dtype=np.float64)
    sell_vol = np.zeros(n, dtype=np.float64)
    buy_count = np.zeros(n, dtype=np.float64)
    sell_count = np.zeros(n, dtype=np.float64)
    large_buy_vol = np.zeros(n, dtype=np.float64)
    large_sell_vol = np.zeros(n, dtype=np.float64)
    sq_ret_sum = np.zeros(n, dtype=np.float64)
    prev_bar_price = np.full(n, np.nan, dtype=np.float64)
    vwap_num = np.zeros(n, dtype=np.float64)
    vwap_den = np.zeros(n, dtype=np.float64)

    trade_total = 0
    trade_dups = 0
    trade_ooo = 0
    last_tid = -1
    last_ts = -1
    running_trade_qty_sum = 0.0
    running_trade_qty_cnt = 0
    current_large_thr = float("inf")
    last_bar_idx_seen = -1

    for dt in dates:
        az = base / f"{symbol}-aggTrades-{dt}.zip"
        if not az.exists():
            continue
        source_files.append({
            "kind": "aggTrades",
            "date": dt,
            "path": str(az),
            "size_bytes": az.stat().st_size,
            "sha256": sha256_file(az),
        })
        with zipfile.ZipFile(az) as zf:
            name = zf.namelist()[0]
            with zf.open(name) as fh:
                reader = csv.reader(io.TextIOWrapper(fh, encoding="utf-8"))
                for row in reader:
                    if not row or not row[0][0].isdigit():
                        continue
                    trade_total += 1
                    tid = int(row[0])
                    if tid == last_tid:
                        trade_dups += 1
                        continue
                    last_tid = tid
                    ts_ms = normalize_timestamp_ms(int(row[5]))
                    if ts_ms >= cutoff_ms:
                        continue
                    if ts_ms < last_ts:
                        trade_ooo += 1
                    else:
                        last_ts = ts_ms
                    bucket_ts = (ts_ms // step_ms) * step_ms
                    idx = ts_to_idx.get(bucket_ts, -1)
                    if idx < 0:
                        continue
                    if idx > last_bar_idx_seen:
                        if running_trade_qty_cnt >= 50:
                            current_large_thr = 3.0 * (running_trade_qty_sum / running_trade_qty_cnt)
                        last_bar_idx_seen = idx
                    p = float(row[1])
                    q = float(row[2])
                    is_bm = row[6].strip().lower() == "true"
                    if not is_bm:
                        buy_vol[idx] += q
                        buy_count[idx] += 1.0
                        if q >= current_large_thr:
                            large_buy_vol[idx] += q
                    else:
                        sell_vol[idx] += q
                        sell_count[idx] += 1.0
                        if q >= current_large_thr:
                            large_sell_vol[idx] += q
                    vwap_num[idx] += p * q
                    vwap_den[idx] += q
                    pp = prev_bar_price[idx]
                    if np.isfinite(pp) and pp > 0.0 and p > 0.0:
                        lr = math.log(p / pp)
                        sq_ret_sum[idx] += lr * lr
                    prev_bar_price[idx] = p
                    running_trade_qty_sum += q
                    running_trade_qty_cnt += 1

    intrabar_rv = np.sqrt(sq_ret_sum)
    vwap = np.where(vwap_den > EPS, vwap_num / np.maximum(vwap_den, EPS), c)

    # bookTicker com parser corrigido da Frente W
    book_zips: list[Path] = []
    if include_book_ticker:
        for dt in dates:
            bz = base / f"{symbol}-bookTicker-{dt}.zip"
            if bz.exists():
                book_zips.append(bz)
                source_files.append({
                    "kind": "bookTicker",
                    "date": dt,
                    "path": str(bz),
                    "size_bytes": bz.stat().st_size,
                    "sha256": sha256_file(bz),
                })

    has_book = len(book_zips) > 0
    if has_book and len(book_zips) > 1 and len(book_zips) == len(dates):
        # Processamento dia-a-dia com passagem causal de prior_state (pico de RAM < 1 GB)
        day_parts: list[dict[str, Any]] = []
        running_state: dict[str, Any] | None = None
        for dt, bz in zip(dates, book_zips):
            day_start_ms = int(datetime.strptime(dt, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000)
            day_end_ms = day_start_ms + 86_400_000
            day_mask = (open_ts >= day_start_ms) & (open_ts < day_end_ms)
            part = aggregate_bookticker_events_to_bars(
                open_ts[day_mask],
                close_ts[day_mask],
                _iter_bookticker_zip_rows([bz]),
                bar_step_ms=step_ms,
                max_staleness_ms=max_staleness_ms,
                cutoff_ms=cutoff_ms,
                prior_state=running_state,
            )
            running_state = part["final_state"]
            day_parts.append(part)

        merged_arrays = {
            k: np.concatenate([p["arrays"][k] for p in day_parts])
            for k in day_parts[0]["arrays"].keys()
        }
        merged_invalid_reasons: dict[str, int] = {}
        for p in day_parts:
            for rk, rv in p["summary"]["invalid_reasons"].items():
                merged_invalid_reasons[rk] = merged_invalid_reasons.get(rk, 0) + int(rv)
        merged_summary = {
            "schema_version": "front_w_bookticker_v2",
            "ordering_key": "(tx_ts, update_id, ev_ts, raw_row_index)",
            "silent_carry_forward_blocked": True,
            "max_staleness_ms": int(max_staleness_ms),
            "n_bars": n,
            "raw_row_count": sum(p["summary"]["raw_row_count"] for p in day_parts),
            "header_rows_skipped": sum(p["summary"]["header_rows_skipped"] for p in day_parts),
            "valid_in_window_raw": sum(p["summary"]["valid_in_window_raw"] for p in day_parts),
            "sorted_event_count": sum(p["summary"]["sorted_event_count"] for p in day_parts),
            "duplicate_exact_count": sum(p["summary"]["duplicate_exact_count"] for p in day_parts),
            "duplicate_update_id_count": sum(p["summary"]["duplicate_update_id_count"] for p in day_parts),
            "out_of_order_input_rows": sum(p["summary"]["out_of_order_input_rows"] for p in day_parts),
            "out_of_window_count": sum(p["summary"]["out_of_window_count"] for p in day_parts),
            "post_cutoff_rejected_count": sum(p["summary"]["post_cutoff_rejected_count"] for p in day_parts),
            "future_rejected_count": sum(p["summary"]["future_rejected_count"] for p in day_parts),
            "invalid_count": sum(p["summary"]["invalid_count"] for p in day_parts),
            "invalid_reasons": merged_invalid_reasons,
            "bars_observed": sum(p["summary"]["bars_observed"] for p in day_parts),
            "bars_stale": sum(p["summary"]["bars_stale"] for p in day_parts),
            "bars_missing": sum(p["summary"]["bars_missing"] for p in day_parts),
            "bars_invalid": sum(p["summary"]["bars_invalid"] for p in day_parts),
            "bars_usable_for_cost": sum(p["summary"]["bars_usable_for_cost"] for p in day_parts),
            "book_latency_ms_p50": float(np.median([p["summary"]["book_latency_ms_p50"] for p in day_parts if p["summary"]["book_latency_ms_p50"] is not None])),
            "book_latency_ms_p95": float(np.max([p["summary"]["book_latency_ms_p95"] for p in day_parts if p["summary"]["book_latency_ms_p95"] is not None])),
            "book_latency_ms_p99": float(np.max([p["summary"]["book_latency_ms_p99"] for p in day_parts if p["summary"]["book_latency_ms_p99"] is not None])),
            "book_latency_ms_max": float(np.max([p["summary"]["book_latency_ms_max"] for p in day_parts if p["summary"]["book_latency_ms_max"] is not None])),
            "output_sha256": compute_arrays_deterministic_sha256(merged_arrays),
        }
        book_res = {"arrays": merged_arrays, "summary": merged_summary}
    elif has_book:
        book_res = aggregate_bookticker_events_to_bars(
            open_ts,
            close_ts,
            _iter_bookticker_zip_rows(book_zips),
            bar_step_ms=step_ms,
            max_staleness_ms=max_staleness_ms,
            cutoff_ms=cutoff_ms,
        )
    else:
        book_res = aggregate_bookticker_events_to_bars(
            open_ts,
            close_ts,
            [],
            bar_step_ms=step_ms,
            max_staleness_ms=max_staleness_ms,
            cutoff_ms=cutoff_ms,
        )

    out_arrays: dict[str, np.ndarray] = {
        "t": open_ts,
        "close_ts": close_ts,
        "o": o,
        "h": h,
        "l": l,
        "c": c,
        "v": v,
        "buy_vol": buy_vol,
        "sell_vol": sell_vol,
        "buy_count": buy_count,
        "sell_count": sell_count,
        "trade_count": buy_count + sell_count,
        "large_buy_vol": large_buy_vol,
        "large_sell_vol": large_sell_vol,
        "intrabar_rv": intrabar_rv,
        "vwap": vwap,
        **book_res["arrays"],
    }

    dataset_sha256 = compute_arrays_deterministic_sha256(out_arrays)
    quality: dict[str, Any] = {
        "schema_version": "front_w_microstructure_v2",
        "m1_bars": n,
        "start_utc": datetime.fromtimestamp(int(open_ts[0]) / 1000.0, tz=timezone.utc).isoformat(),
        "end_utc": datetime.fromtimestamp(int(close_ts[-1]) / 1000.0, tz=timezone.utc).isoformat(),
        "cutoff_ms": int(cutoff_ms),
        "kline_duplicates": kline_dups,
        "kline_post_cutoff_rejected": kline_post_cutoff,
        "kline_gaps": gaps,
        "trade_total_rows": trade_total,
        "trade_duplicates": trade_dups,
        "trade_out_of_order": trade_ooo,
        "has_book": has_book,
        "book_summary": book_res["summary"],
        "dataset_output_sha256": dataset_sha256,
    }

    return {
        "symbol": symbol,
        "market": market,
        "dates": list(dates),
        "provenance": DATA_PROVENANCE_REAL_PUBLIC,
        "has_book": has_book,
        "source_files": source_files,
        "quality": quality,
        "arrays": out_arrays,
    }


# ---------------------------------------------------------------------------
# Expansão histórica offline: klines 1m mensais + fundingRate oficial
# ---------------------------------------------------------------------------
def load_binance_vision_monthly_klines_and_funding(
    klines_dir: str | Path,
    funding_dir: str | Path,
    symbol: str,
    months: Sequence[str],
    *,
    market: str = MARKET_CRYPTO_FUTURES,
    cutoff_ms: int = DEV_CUTOFF_MS,
) -> dict[str, Any]:
    """Carrega klines 1m mensais e fundingRate oficial da Binance Vision UM Futures (< DEV_CUTOFF_MS)."""
    validate_market_isolation(market, market, DATA_CLASS_TRADES, DATA_PROVENANCE_REAL_PUBLIC)
    k_base = Path(klines_dir)
    f_base = Path(funding_dir)

    source_files: list[dict[str, Any]] = []
    klines_rows: list[tuple[int, int, float, float, float, float, float]] = []
    seen_ots: set[int] = set()
    kline_dups = 0
    kline_post_cutoff = 0

    for m in months:
        kz = k_base / f"{symbol}-1m-{m}.zip"
        if not kz.exists():
            raise FileNotFoundError(f"Missing monthly klines archive: {kz}")
        source_files.append({
            "kind": "monthly_klines_1m",
            "month": m,
            "path": str(kz),
            "url": f"https://data.binance.vision/data/futures/um/monthly/klines/{symbol}/1m/{symbol}-1m-{m}.zip",
            "size_bytes": kz.stat().st_size,
            "sha256": sha256_file(kz),
        })
        with zipfile.ZipFile(kz) as zf:
            name = zf.namelist()[0]
            with zf.open(name) as fh:
                reader = csv.reader(io.TextIOWrapper(fh, encoding="utf-8"))
                for row in reader:
                    if not row or not row[0][0].isdigit():
                        continue
                    ots = normalize_timestamp_ms(int(row[0]))
                    cts = normalize_timestamp_ms(int(row[6]))
                    if ots >= cutoff_ms or cts >= cutoff_ms:
                        kline_post_cutoff += 1
                        continue
                    if ots in seen_ots:
                        kline_dups += 1
                        continue
                    seen_ots.add(ots)
                    klines_rows.append((
                        ots, cts,
                        float(row[1]), float(row[2]), float(row[3]), float(row[4]), float(row[5]),
                    ))

    klines_rows.sort(key=lambda r: r[0])
    n = len(klines_rows)
    open_ts = np.array([r[0] for r in klines_rows], dtype=np.int64)
    close_ts = np.array([r[1] for r in klines_rows], dtype=np.int64)
    o = np.array([r[2] for r in klines_rows], dtype=np.float64)
    h = np.array([r[3] for r in klines_rows], dtype=np.float64)
    l = np.array([r[4] for r in klines_rows], dtype=np.float64)
    c = np.array([r[5] for r in klines_rows], dtype=np.float64)
    v = np.array([r[6] for r in klines_rows], dtype=np.float64)
    gaps = int(np.sum(np.diff(open_ts) != DEFAULT_BAR_STEP_MS))

    # Funding rate oficial (Binance Vision monthly fundingRate: calc_time, funding_interval_hours, last_funding_rate)
    funding_events: list[tuple[int, int, float]] = []
    seen_ft: set[int] = set()
    funding_dups = 0
    funding_post_cutoff = 0

    for m in months:
        fz = f_base / f"{symbol}-fundingRate-{m}.zip"
        if not fz.exists():
            continue
        source_files.append({
            "kind": "monthly_fundingRate",
            "month": m,
            "path": str(fz),
            "url": f"https://data.binance.vision/data/futures/um/monthly/fundingRate/{symbol}/{symbol}-fundingRate-{m}.zip",
            "size_bytes": fz.stat().st_size,
            "sha256": sha256_file(fz),
        })
        with zipfile.ZipFile(fz) as zf:
            name = zf.namelist()[0]
            with zf.open(name) as fh:
                reader = csv.reader(io.TextIOWrapper(fh, encoding="utf-8"))
                for row in reader:
                    if not row or not row[0][0].isdigit():
                        continue
                    calc_time = normalize_timestamp_ms(int(row[0]))
                    if calc_time >= cutoff_ms:
                        funding_post_cutoff += 1
                        continue
                    if calc_time in seen_ft:
                        funding_dups += 1
                        continue
                    seen_ft.add(calc_time)
                    interval_h = int(row[1]) if len(row) > 1 and row[1].strip().isdigit() else 8
                    rate = float(row[2]) if len(row) > 2 else float(row[1])
                    funding_events.append((calc_time, interval_h, rate))

    funding_events.sort(key=lambda e: e[0])
    funding_times = np.array([e[0] for e in funding_events], dtype=np.int64)
    funding_rates_bps = np.array([e[2] * 10_000.0 for e in funding_events], dtype=np.float64)

    # Cobertura por dia da semana UTC
    weekday_names = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    weekday_counts = {w: 0 for w in weekday_names}
    for ts in open_ts[::60]:  # amostra 1/hora (exato pois 60 barras/hora)
        dt_utc = datetime.fromtimestamp(int(ts) / 1000.0, tz=timezone.utc)
        weekday_counts[weekday_names[dt_utc.weekday()]] += 60

    out_arrays = {
        "t": open_ts,
        "close_ts": close_ts,
        "o": o,
        "h": h,
        "l": l,
        "c": c,
        "v": v,
        "funding_times": funding_times,
        "funding_rates_bps": funding_rates_bps,
    }

    return {
        "symbol": symbol,
        "market": market,
        "months": list(months),
        "provenance": DATA_PROVENANCE_REAL_PUBLIC,
        "source_files": source_files,
        "arrays": out_arrays,
        "quality": {
            "m1_bars": n,
            "calendar_days": round(n / 1440.0, 2),
            "start_utc": datetime.fromtimestamp(int(open_ts[0]) / 1000.0, tz=timezone.utc).isoformat(),
            "end_utc": datetime.fromtimestamp(int(close_ts[-1]) / 1000.0, tz=timezone.utc).isoformat(),
            "kline_duplicates": kline_dups,
            "kline_post_cutoff_rejected": kline_post_cutoff,
            "kline_gaps": gaps,
            "weekday_bar_counts": weekday_counts,
            "funding_events_observed": len(funding_events),
            "funding_duplicates": funding_dups,
            "funding_post_cutoff_rejected": funding_post_cutoff,
            "funding_classification": "OBSERVED" if len(funding_events) > 0 else "ESTIMATED",
            "funding_bps_mean": round(float(np.mean(funding_rates_bps)), 4) if funding_rates_bps.size else None,
            "funding_bps_p50": round(float(np.median(funding_rates_bps)), 4) if funding_rates_bps.size else None,
            "funding_bps_p95": round(float(np.percentile(funding_rates_bps, 95)), 4) if funding_rates_bps.size else None,
            "funding_bps_max": round(float(np.max(funding_rates_bps)), 4) if funding_rates_bps.size else None,
            "funding_bps_min": round(float(np.min(funding_rates_bps)), 4) if funding_rates_bps.size else None,
            "output_sha256": compute_arrays_deterministic_sha256(out_arrays),
        },
    }


# ---------------------------------------------------------------------------
# Reavaliação Antes vs Depois (Frentes T, U, V)
# ---------------------------------------------------------------------------
def compare_before_after_dataset(
    dataset_id: str,
    old_npz_path: str | Path,
    new_arrays: Mapping[str, np.ndarray],
    new_book_summary: Mapping[str, Any],
) -> dict[str, Any]:
    """Compara métricas ANTES (parser Frente H com carry-forward) vs DEPOIS (parser Frente W)."""
    old = np.load(old_npz_path)
    c = old["c"].astype(np.float64)
    h = old["h"].astype(np.float64)
    l = old["l"].astype(np.float64)
    n = len(c)

    # ANTES (Frente H)
    old_bid = old["bid"].astype(np.float64)
    old_ask = old["ask"].astype(np.float64)
    old_sp = old["spread_bps"].astype(np.float64)
    old_mid = 0.5 * (old_bid + old_ask)
    old_valid_mask = np.isfinite(old_sp) & np.isfinite(old_mid) & (old_mid > 0)
    old_div_bps = np.where(old_valid_mask, np.abs(c - old_mid) / np.maximum(c, EPS) * 10_000.0, np.nan)
    old_div_gt20 = int(np.sum(np.isfinite(old_div_bps) & (old_div_bps > 20.0)))
    old_max_div = float(np.nanmax(old_div_bps)) if np.any(np.isfinite(old_div_bps)) else 0.0

    # DEPOIS (Frente W)
    new_sp = new_arrays["spread_bps"].astype(np.float64)
    new_mid = new_arrays["mid"].astype(np.float64)
    new_usable = new_arrays["l1_usable_for_cost_analysis"].astype(bool)
    new_div_bps = np.where(new_usable, np.abs(c - new_mid) / np.maximum(c, EPS) * 10_000.0, np.nan)
    new_div_gt20 = int(np.sum(np.isfinite(new_div_bps) & (new_div_bps > 20.0)))
    new_max_div = float(np.nanmax(new_div_bps)) if np.any(np.isfinite(new_div_bps)) else 0.0

    old_sp_v = old_sp[old_valid_mask]
    new_sp_v = new_sp[new_usable]

    # Impacto sobre custos e métricas de horizonte (M1, M5, M15, H1)
    horizon_comparison: dict[str, Any] = {}
    for h_item in HORIZONS_MINUTES:
        h_label, h_min = (h_item[0], int(h_item[1])) if isinstance(h_item, (tuple, list)) else (f"M{int(h_item)}" if int(h_item) < 60 else "H1", int(h_item))
        # Retorno bruto direcional simples (follow-previous-bar) apenas para medir sensibilidade
        # das métricas de custo/excursão à remoção das barras stale/missing — nunca estratégia!
        if n <= h_min + 2:
            continue
        fwd_ret_bps = (c[h_min:] - c[:-h_min]) / np.maximum(c[:-h_min], EPS) * 10_000.0
        abs_move_bps = np.abs(fwd_ret_bps)
        # Máscara válida antes vs depois no instante de entrada t
        m_old = old_valid_mask[:-h_min]
        m_new = new_usable[:-h_min]
        # MFE/MAE simétrico sobre horizonte h_min
        mfe_list = []
        mae_list = []
        for idx in range(n - h_min):
            win_h = np.max(h[idx + 1 : idx + h_min + 1])
            win_l = np.min(l[idx + 1 : idx + h_min + 1])
            up_bps = (win_h - c[idx]) / max(c[idx], EPS) * 10_000.0
            dn_bps = (c[idx] - win_l) / max(c[idx], EPS) * 10_000.0
            mfe_list.append(max(up_bps, dn_bps))
            mae_list.append(min(up_bps, dn_bps))
        mfe_arr = np.asarray(mfe_list, dtype=np.float64)
        mae_arr = np.asarray(mae_list, dtype=np.float64)

        # EV líquido de sinal trivial causal (sign(ret_1)) para medir delta Antes vs Depois + delay d=0,1,2
        prev_ret = np.diff(c, prepend=c[0])
        sig = np.where(prev_ret[:-h_min] > 0, 1.0, -1.0)
        gross_pnl = sig * fwd_ret_bps
        cost_old = BINANCE_FUTURES_TAKER_ROUNDTRIP_BPS + np.where(m_old, old_sp[:-h_min], np.nan)
        cost_new = BINANCE_FUTURES_TAKER_ROUNDTRIP_BPS + np.where(m_new, new_sp[:-h_min], np.nan)

        net_old = (gross_pnl - cost_old)[m_old]
        net_new = (gross_pnl - cost_new)[m_new]
        ci_old = moving_block_bootstrap_ci(net_old, block_len=max(10, h_min), n_boot=300, seed=42)
        ci_new = moving_block_bootstrap_ci(net_new, block_len=max(10, h_min), n_boot=300, seed=42)

        # Sensibilidade à defasagem d=0, 1, 2
        delay_ev_new: dict[str, float] = {}
        for d in (0, 1, 2):
            if n > h_min + d + 2:
                fwd_d = (c[h_min + d :] - c[d : n - h_min]) / np.maximum(c[d : n - h_min], EPS) * 10_000.0
                sig_d = sig[: len(fwd_d)]
                m_d = new_usable[d : n - h_min]
                sp_d = new_sp[d : n - h_min]
                net_d = (sig_d * fwd_d - (BINANCE_FUTURES_TAKER_ROUNDTRIP_BPS + sp_d))[m_d]
                delay_ev_new[f"d{d}"] = round(float(np.mean(net_d)), 4) if net_d.size else float("nan")

        horizon_comparison[h_label] = {
            "n_before": int(np.sum(m_old)),
            "n_after": int(np.sum(m_new)),
            "discarded_bars": int(np.sum(m_old) - np.sum(m_new)),
            "abs_move_p50_before": round(float(np.median(abs_move_bps[m_old])), 4),
            "abs_move_p50_after": round(float(np.median(abs_move_bps[m_new])), 4),
            "mfe_p50_before": round(float(np.median(mfe_arr[m_old])), 4),
            "mfe_p50_after": round(float(np.median(mfe_arr[m_new])), 4),
            "mae_p50_before": round(float(np.median(mae_arr[m_old])), 4),
            "mae_p50_after": round(float(np.median(mae_arr[m_new])), 4),
            "gross_wr_before": round(float(np.mean(gross_pnl[m_old] > 0)), 4),
            "gross_wr_after": round(float(np.mean(gross_pnl[m_new] > 0)), 4),
            "net_ev_bps_before": round(float(np.mean(net_old)), 4),
            "net_ev_bps_after": round(float(np.mean(net_new)), 4),
            "net_ev_ci95_before": [round(float(ci_old["lcb_95"]), 4), round(float(ci_old["ucb_95"]), 4)],
            "net_ev_ci95_after": [round(float(ci_new["lcb_95"]), 4), round(float(ci_new["ucb_95"]), 4)],
            "delay_sensitivity_ev_bps_after": delay_ev_new,
        }

    return {
        "dataset_id": dataset_id,
        "n_bars_total": n,
        "before_front_h": {
            "l1_claimed_valid_bars": int(np.sum(old_valid_mask)),
            "divergent_close_mid_gt_20bps_bars": old_div_gt20,
            "max_abs_close_mid_bps": round(old_max_div, 4),
            "spread_bps_mean": round(float(np.mean(old_sp_v)), 4) if old_sp_v.size else None,
            "spread_bps_p50": round(float(np.median(old_sp_v)), 4) if old_sp_v.size else None,
            "spread_bps_p95": round(float(np.percentile(old_sp_v, 95)), 4) if old_sp_v.size else None,
            "spread_bps_p99": round(float(np.percentile(old_sp_v, 99)), 4) if old_sp_v.size else None,
            "spread_bps_max": round(float(np.max(old_sp_v)), 4) if old_sp_v.size else None,
        },
        "after_front_w": {
            "bars_observed": int(new_book_summary["bars_observed"]),
            "bars_stale": int(new_book_summary["bars_stale"]),
            "bars_missing": int(new_book_summary["bars_missing"]),
            "bars_invalid": int(new_book_summary["bars_invalid"]),
            "bars_usable_for_cost": int(new_book_summary["bars_usable_for_cost"]),
            "discarded_from_l1_cost": int(n - new_book_summary["bars_usable_for_cost"]),
            "divergent_close_mid_gt_20bps_bars": new_div_gt20,
            "max_abs_close_mid_bps": round(new_max_div, 4),
            "spread_bps_mean": round(float(np.mean(new_sp_v)), 4) if new_sp_v.size else None,
            "spread_bps_p50": round(float(np.median(new_sp_v)), 4) if new_sp_v.size else None,
            "spread_bps_p95": round(float(np.percentile(new_sp_v, 95)), 4) if new_sp_v.size else None,
            "spread_bps_p99": round(float(np.percentile(new_sp_v, 99)), 4) if new_sp_v.size else None,
            "spread_bps_max": round(float(np.max(new_sp_v)), 4) if new_sp_v.size else None,
            "out_of_order_input_rows": int(new_book_summary["out_of_order_input_rows"]),
            "future_rejected_count": int(new_book_summary["future_rejected_count"]),
            "duplicate_exact_count": int(new_book_summary["duplicate_exact_count"]),
        },
        "horizon_comparison": horizon_comparison,
    }


# ---------------------------------------------------------------------------
# Verificação de causalidade (perturbação futura, MAX_ABS_DIFF = 0.0)
# ---------------------------------------------------------------------------
def verify_front_w_causality(
    open_ts: np.ndarray,
    close_ts: np.ndarray,
    rows: Sequence[Sequence[Any]],
    cut_bar_idx: int,
    *,
    max_staleness_ms: int = DEFAULT_MAX_STALENESS_MS,
) -> dict[str, Any]:
    """Executa testes de causalidade no agregador bookTicker exigindo MAX_ABS_DIFF = 0.0 <= cut_bar_idx."""
    base = aggregate_bookticker_events_to_bars(
        open_ts, close_ts, rows, max_staleness_ms=max_staleness_ms
    )["arrays"]
    cut_close = int(close_ts[cut_bar_idx])

    numeric_keys = (
        "bid", "ask", "mid", "bid_qty", "ask_qty", "spread_bps",
        "mean_spread_bps", "max_spread_bps", "mean_liq_imb", "ofi_book",
        "book_bar_tick_count", "book_update_count", "first_book_tx_ts", "last_book_tx_ts",
        "observation_age_ms", "effective_obs_lag_ms",
    )

    def _max_diff_prefix(other: Mapping[str, np.ndarray]) -> float:
        max_d = 0.0
        for k in numeric_keys:
            a = np.asarray(base[k][: cut_bar_idx + 1], dtype=np.float64)
            b = np.asarray(other[k][: cut_bar_idx + 1], dtype=np.float64)
            both_nan = np.isnan(a) & np.isnan(b)
            one_nan = np.isnan(a) ^ np.isnan(b)
            if np.any(one_nan):
                return float("inf")
            valid = ~both_nan
            if np.any(valid):
                d = float(np.max(np.abs(a[valid] - b[valid])))
                if d > max_d:
                    max_d = d
        # Também verifica igualdade exata de status e flags booleanas
        for k in ("book_missing", "book_stale", "l1_usable_for_cost_analysis", "book_quality_status", "sync_state"):
            if not np.array_equal(base[k][: cut_bar_idx + 1], other[k][: cut_bar_idx + 1]):
                return float("inf")
        return max_d

    # 1. Alteração de eventos posteriores ao cut_close
    altered_future = []
    for r in rows:
        rr = list(r)
        if len(rr) >= 7 and str(rr[0]).strip().isdigit() and int(rr[5]) > cut_close:
            rr[1] = str(float(rr[1]) * 1.25)
            rr[3] = str(float(rr[3]) * 1.30)
        altered_future.append(rr)
    diff_alter = _max_diff_prefix(
        aggregate_bookticker_events_to_bars(open_ts, close_ts, altered_future, max_staleness_ms=max_staleness_ms)["arrays"]
    )

    # 2. Remoção de eventos futuros
    removed_future = [
        r for r in rows
        if not (len(r) >= 7 and str(r[0]).strip().isdigit() and int(r[5]) > cut_close)
    ]
    diff_remove = _max_diff_prefix(
        aggregate_bookticker_events_to_bars(open_ts, close_ts, removed_future, max_staleness_ms=max_staleness_ms)["arrays"]
    )

    # 3. Reordenação reversa dos arquivos de entrada
    reordered = list(reversed(rows))
    diff_reorder = _max_diff_prefix(
        aggregate_bookticker_events_to_bars(open_ts, close_ts, reordered, max_staleness_ms=max_staleness_ms)["arrays"]
    )

    # 4. Inclusão de eventos atrasados (ev_ts > close_ts da barra cut_bar_idx)
    delayed_event = [
        "999999999999", "99999.0", "1.0", "100001.0", "1.0",
        str(int(open_ts[cut_bar_idx]) + 1000),
        str(cut_close + 5000),  # ev_ts > close_ts -> deve ser rejeitado!
    ]
    diff_delayed = _max_diff_prefix(
        aggregate_bookticker_events_to_bars(open_ts, close_ts, list(rows) + [delayed_event], max_staleness_ms=max_staleness_ms)["arrays"]
    )

    # 5. Duplicação exata de todos os eventos
    duplicated = list(rows) + list(rows)
    diff_dup = _max_diff_prefix(
        aggregate_bookticker_events_to_bars(open_ts, close_ts, duplicated, max_staleness_ms=max_staleness_ms)["arrays"]
    )

    # 6. Alteração de eventos fora da janela
    out_of_win = [
        ["888888888888", "50000.0", "1.0", "50001.0", "1.0", str(int(open_ts[0]) - 120_000), str(int(open_ts[0]) - 119_990)],
        ["888888888889", "50000.0", "1.0", "50001.0", "1.0", str(int(close_ts[-1]) + 120_000), str(int(close_ts[-1]) + 120_010)],
    ]
    diff_oow = _max_diff_prefix(
        aggregate_bookticker_events_to_bars(open_ts, close_ts, list(rows) + out_of_win, max_staleness_ms=max_staleness_ms)["arrays"]
    )

    max_all = max(diff_alter, diff_remove, diff_reorder, diff_delayed, diff_dup, diff_oow)
    return {
        "alter_future_max_abs_diff": diff_alter,
        "remove_future_max_abs_diff": diff_remove,
        "reorder_input_max_abs_diff": diff_reorder,
        "delayed_event_max_abs_diff": diff_delayed,
        "duplicate_events_max_abs_diff": diff_dup,
        "out_of_window_max_abs_diff": diff_oow,
        "MAX_ABS_DIFF": max_all,
        "passed": max_all == 0.0,
    }
