"""Gera probabilidades-v1.json ao lado do estudo antigo, sem substituí-lo."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import numpy as np

from app.probability import evaluate_frame, with_suggestion
from app.protocol import INTERVAL_MS
from app.safety import ASSETS

ROOT = Path(__file__).resolve().parents[2]
NPZ = ROOT / "backend" / "data" / "m1.npz"
OUT = ROOT / "backend" / "artifacts" / "probabilidades-v1.json"
AUDIT = ROOT / "backend" / "artifacts" / "auditoria-dados-v1.json"
PRIOR = ROOT / "backend" / "artifacts" / "estudo.json"
MIN_CANDLES_PER_ASSET = 10_000
MAX_MISSING_1M_BARS = 50


def resample(t, o, h, l, c, v, interval: str):
    if interval == "1m":
        return t, o, h, l, c, v
    bar = INTERVAL_MS[interval]
    base = 60_000
    need = bar // base
    index = {int(ts): i for i, ts in enumerate(t)}
    buckets: dict[int, list[int]] = {}
    for ts in t:
        buckets.setdefault((int(ts) // bar) * bar, []).append(int(ts))
    rows = []
    for start, stamps in buckets.items():
        expected = [start + i * base for i in range(need)]
        if stamps != expected or any(stamp not in index for stamp in expected):
            continue
        picked = [index[stamp] for stamp in expected]
        rows.append(
            (
                start,
                float(o[picked[0]]),
                float(np.max(h[picked])),
                float(np.min(l[picked])),
                float(c[picked[-1]]),
                float(np.sum(v[picked])),
            )
        )
    rows.sort()
    if not rows:
        empty = np.array([])
        return empty, empty, empty, empty, empty, empty
    arr = list(zip(*rows))
    return tuple(np.array(col) for col in arr)


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def audit_npz(path: Path) -> dict:
    symbols = {}
    with np.load(path, allow_pickle=False) as payload:
        for symbol in ASSETS:
            key = f"{symbol}_t"
            required = [f"{symbol}_{part}" for part in "ohlcv"]
            if key not in payload.files or any(name not in payload.files for name in required):
                symbols[symbol] = {"present": False, "missing_fields": [name for name in [key, *required] if name not in payload.files]}
                continue
            times = np.asarray(payload[key], dtype=np.int64)
            unique, counts = np.unique(times, return_counts=True)
            deltas = np.diff(unique)
            duplicates = int(len(times) - len(unique))
            non_monotonic = int(np.sum(np.diff(times) <= 0)) if len(times) > 1 else 0
            gaps = int(np.sum(deltas != 60_000)) if len(deltas) else 0
            missing_bars = int(sum(max(0, int(delta // 60_000) - 1) for delta in deltas if delta > 60_000 and delta % 60_000 == 0))
            irregular = int(np.sum(deltas % 60_000 != 0)) if len(deltas) else 0
            o, h, l, c, v = (np.asarray(payload[f"{symbol}_{part}"], dtype=float) for part in "ohlcv")
            finite = np.isfinite(np.column_stack((o, h, l, c, v))).all(axis=1)
            invalid = (
                ~finite
                | (o <= 0)
                | (c <= 0)
                | (h < np.maximum(o, c))
                | (l > np.minimum(o, c))
                | (h < l)
                | (v < 0)
            )
            symbols[symbol] = {
                "present": True,
                "count": int(len(times)),
                "unique": int(len(unique)),
                "duplicate_timestamps": duplicates,
                "non_monotonic_steps": non_monotonic,
                "gaps_not_60s": gaps,
                "missing_1m_bars": missing_bars,
                "irregular_time_steps": irregular,
                "invalid_ohlc": int(np.sum(invalid)),
                "first_ms": int(unique[0]) if len(unique) else None,
                "last_ms": int(unique[-1]) if len(unique) else None,
            }
    return {
        "file": str(path.name),
        "source": "XGlobal public historical candles endpoint (not independently verified as IQ Option execution feed)",
        "sha256": file_sha256(path),
        "bytes": path.stat().st_size,
        "symbols": symbols,
        "coverage_days": {
            symbol: (
                round((row["last_ms"] - row["first_ms"]) / 86_400_000, 3)
                if row.get("present") and row.get("first_ms") is not None and row.get("last_ms") is not None
                else None
            )
            for symbol, row in symbols.items()
        },
        "note": "Auditoria de continuidade temporal e integridade OHLCV. Fonte XGlobal; não comprova equivalência com o feed de execução da IQ Option. Não altera m1.npz nem estudo.json.",
    }


def data_quality_errors(audit: dict) -> list[str]:
    """Bloqueia treino com ativo ausente, amostra curta, timestamp duplicado ou OHLCV inválido."""
    errors = []
    for symbol in ASSETS:
        row = audit.get("symbols", {}).get(symbol) or {"present": False}
        if not row.get("present"):
            errors.append(f"{symbol}: dados ou campos ausentes")
            continue
        if int(row.get("count") or 0) < MIN_CANDLES_PER_ASSET:
            errors.append(f"{symbol}: amostra curta ({row.get('count', 0)} candles)")
        if int(row.get("duplicate_timestamps") or 0) > 0:
            errors.append(f"{symbol}: timestamps duplicados")
        if int(row.get("non_monotonic_steps") or 0) > 0:
            errors.append(f"{symbol}: timestamps fora de ordem")
        if int(row.get("missing_1m_bars") or 0) > MAX_MISSING_1M_BARS:
            errors.append(f"{symbol}: lacunas de {row.get('missing_1m_bars')} candles excedem o limite")
        if int(row.get("irregular_time_steps") or 0) > 0:
            errors.append(f"{symbol}: timestamps fora da grade de 1 minuto")
        if int(row.get("invalid_ohlc") or 0) > 0:
            errors.append(f"{symbol}: {row.get('invalid_ohlc')} candles com OHLCV inválido")
    return errors


def main() -> None:
    if not NPZ.exists():
        raise SystemExit(f"sem {NPZ}")
    prior_hash = file_sha256(PRIOR) if PRIOR.exists() else None
    audit = audit_npz(NPZ)
    AUDIT.parent.mkdir(parents=True, exist_ok=True)
    AUDIT.write_text(json.dumps(audit, ensure_ascii=False, indent=2))
    quality_errors = data_quality_errors(audit)
    if quality_errors:
        raise SystemExit("treinamento bloqueado por qualidade dos dados:\n- " + "\n- ".join(quality_errors))
    assets = {}
    for symbol in ASSETS:
        key = f"{symbol}_t"
        if key not in np.load(NPZ).files:
            assets[symbol] = {}
            continue
        print(symbol, flush=True)
        npz = np.load(NPZ)
        t, o, h, l, c, v = (npz[f"{symbol}_{part}"] for part in "tohlcv")
        assets[symbol] = {}
        for interval in ("1m", "5m", "15m", "30m", "1h"):
            frame = resample(t, o, h, l, c, v, interval)
            if len(frame[0]) < 200:
                continue
            row = evaluate_frame(*frame, interval)
            assets[symbol][interval] = row
            print(
                f"  {interval} p={row['p_up']:.3f} brier={row['brier_oos']} holdout_n={row['holdout_suggestions']['n']}",
                flush=True,
            )
    payload = {
        "version": "probabilidades-v1",
        "generated_at_ms": int(time.time() * 1000),
        "does_not_replace": "estudo.json",
        "prior_estudo_sha256": prior_hash,
        "horizon": 1,
        "threshold_rule": "grade 0.52, 0.55, 0.58, 0.60 escolhida no bloco de validação do desenvolvimento; senão 0.55",
        "calibration": "Platt ou isotônica, ajustados só na fatia de calibração anterior ao teste. Isotônica só se o Brier na validação for melhor e n>=500.",
        "assets": assets,
        "data_audit": audit,
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2))
    AUDIT.write_text(json.dumps(audit, ensure_ascii=False, indent=2))
    if prior_hash and file_sha256(PRIOR) != prior_hash:
        raise SystemExit("estudo.json foi alterado — isso não pode acontecer")
    print(f"salvo {OUT}", flush=True)


if __name__ == "__main__":
    main()
