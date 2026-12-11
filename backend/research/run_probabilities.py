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
    payload = np.load(path)
    symbols = {}
    for symbol in ASSETS:
        key = f"{symbol}_t"
        if key not in payload.files:
            symbols[symbol] = {"present": False}
            continue
        times = payload[key]
        unique, counts = np.unique(times, return_counts=True)
        duplicates = int(np.sum(counts > 1))
        gaps = int(np.sum(np.diff(unique) != 60_000)) if len(unique) > 1 else 0
        symbols[symbol] = {
            "present": True,
            "count": int(len(times)),
            "unique": int(len(unique)),
            "duplicate_timestamps": duplicates,
            "gaps_not_60s": gaps,
            "first_ms": int(unique[0]) if len(unique) else None,
            "last_ms": int(unique[-1]) if len(unique) else None,
        }
    return {
        "file": str(path.name),
        "sha256": file_sha256(path),
        "bytes": path.stat().st_size,
        "symbols": symbols,
        "note": "Contagem do arquivo M1 já baixado. Este relatório não regrava o npz nem o estudo.json.",
    }


def main() -> None:
    if not NPZ.exists():
        raise SystemExit(f"sem {NPZ}")
    prior_hash = file_sha256(PRIOR) if PRIOR.exists() else None
    audit = audit_npz(NPZ)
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
