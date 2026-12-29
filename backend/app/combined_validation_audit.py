"""Auditoria somente de leitura da validação, mais registro das vagas congeladas."""
from __future__ import annotations

from typing import Any

NAMES = {
    "sign_entropy": "Entropia dos sinais",
    "autocorr_regime": "Regime de autocorrelação",
    "pattern_match": "Padrões repetidos",
    "round_number": "Níveis de preço",
    "candle_flow": "Posição do fechamento",
    "change_point": "Mudança de regime",
    "move_speed": "Velocidade do movimento",
    "move_acceleration": "Aceleração do movimento",
    "exhaustion": "Exaustão",
    "trend_vol_context": "Contexto de tendência e volatilidade",
    "pullback": "Pullback",
    "sr_breakout": "Rompimento de suporte/resistência",
    "sr_bounce": "Rejeição em suporte/resistência",
    "engulfing": "Engolfo",
    "rsi": "RSI",
    "ma_cross": "Cruzamento de médias",
    "bollinger": "Bandas de Bollinger",
    "htf_confirm": "Confirmação em tempo gráfico maior",
    "market_breadth": "Amplitude do mercado",
    "online_logit": "Logística online reconstruída",
    "cross_asset_lead": "Antecipação entre ativos",
    "frozen_logit": "Logística congelada",
    "swing_structure": "Estrutura de topos e fundos",
    "double_reversal": "Topo duplo/fundo duplo",
    "combined_tools": "Modelo combinado",
}

SLOT_SCHEMA = """
CREATE TABLE IF NOT EXISTS combined_validation_slots (
    slot_key TEXT PRIMARY KEY,
    model_version TEXT NOT NULL,
    period_start_ms INTEGER NOT NULL,
    domain TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    model_id TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS combined_validation_slot_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    slot_key TEXT NOT NULL,
    model_id TEXT NOT NULL,
    event TEXT NOT NULL,
    reason TEXT NOT NULL,
    at_ms INTEGER NOT NULL,
    UNIQUE (model_id, event)
);
"""


def direction_name(value: int) -> str:
    return "CALL" if value > 0 else "PUT" if value < 0 else "NONE"


def register_slots(engine: Any, now_ms: int) -> None:
    """Registra uma única vaga por célula/versão/período. Idempotente entre reinícios."""
    from app.combined_validation import CELLS, MODEL_VERSION

    engine._conn.executescript(SLOT_SCHEMA)
    row = engine._conn.execute("SELECT value FROM combined_validation_meta WHERE key='freeze_ms'").fetchone()
    if row is None:
        return
    freeze = int(row["value"])
    for domain, interval in CELLS:
        key = f"{MODEL_VERSION}:{freeze}:{domain}:{interval}"
        canonical = engine._conn.execute(
            "SELECT model_id FROM combined_validation_slots WHERE slot_key=?", (key,)
        ).fetchone()
        variants = engine._conn.execute(
            """SELECT id, active, created_at_ms, retired_at_ms, retire_reason, cohort
               FROM discovery_variants
               WHERE family='combined_tools' AND domain=? AND interval=?
                 AND cohort IN ('classic_tools','frozen_combined','frozen_combined_duplicate')
               ORDER BY created_at_ms, rowid""",
            (domain, interval),
        ).fetchall()
        if not variants:
            continue
        if canonical is None:
            canonical_id = variants[0]["id"]
            engine._conn.execute(
                """INSERT OR IGNORE INTO combined_validation_slots
                   (slot_key, model_version, period_start_ms, domain, timeframe, model_id)
                   VALUES (?,?,?,?,?,?)""",
                (key, MODEL_VERSION, freeze, domain, interval, canonical_id),
            )
        else:
            canonical_id = canonical["model_id"]
        for v in variants:
            engine._conn.execute(
                """INSERT OR IGNORE INTO combined_validation_slot_events
                   (slot_key, model_id, event, reason, at_ms) VALUES (?,?,?,?,?)""",
                (
                    key, v["id"], "CREATE",
                    "vaga_original_da_celula" if v["id"] == canonical_id else "criacao_duplicada_detectada",
                    int(v["created_at_ms"]),
                ),
            )
            if v["id"] != canonical_id and int(v["active"]) == 1:
                engine._conn.execute(
                    """UPDATE discovery_variants SET active=0, cohort='frozen_combined_duplicate',
                       retired_at_ms=?, retire_reason='duplicado_modelo_congelado' WHERE id=?""",
                    (int(now_ms), v["id"]),
                )
                engine._conn.execute("UPDATE variant_registry SET retired=1 WHERE model_id=?", (v["id"],))
                closed_at, reason = int(now_ms), "duplicado_modelo_congelado"
            elif v["id"] != canonical_id:
                closed_at = int(v["retired_at_ms"] or now_ms)
                reason = v["retire_reason"] or "vaga_duplicada_inativa"
            elif int(v["active"]) == 0:
                closed_at = int(v["retired_at_ms"] or now_ms)
                reason = v["retire_reason"] or "vaga_inativa"
            else:
                continue
            engine._conn.execute(
                """INSERT OR IGNORE INTO combined_validation_slot_events
                   (slot_key, model_id, event, reason, at_ms) VALUES (?,?,?,?,?)""",
                (key, v["id"], "CLOSE", reason, closed_at),
            )
    # Impede nova vaga ativa para uma célula já registrada, inclusive após reinício.
    engine._conn.executescript("""
CREATE TRIGGER IF NOT EXISTS combined_validation_one_active_slot_cohort
BEFORE UPDATE OF cohort, active ON discovery_variants
WHEN NEW.family='combined_tools' AND NEW.active=1 AND NEW.cohort IN ('classic_tools','frozen_combined')
BEGIN
 SELECT CASE WHEN EXISTS (
   SELECT 1 FROM combined_validation_slots s
   JOIN discovery_variants v ON v.id=s.model_id
   WHERE s.domain=NEW.domain AND s.timeframe=NEW.interval
     AND s.model_id != NEW.id
 ) THEN RAISE(ABORT, 'frozen combined cell already has a slot') END;
END;
""")
    engine._conn.commit()


def market_move(r: Any) -> int | None:
    outcome = r["outcome"]
    if outcome is None:
        return None
    if outcome == "UP":
        return 1
    if outcome == "DOWN":
        return -1
    if outcome == "TIE" or int(r["tie"] or 0) == 1:
        return 0
    if outcome == "WIN":
        return int(r["direction"])
    if outcome == "LOSS":
        return -int(r["direction"])
    return None


def base_rate_audit(rows: list, resolved: list, freeze: int | None) -> tuple[float | None, dict]:
    if not resolved:
        return None, {
            "source": "combined_validation_records",
            "n": 0,
            "period": None,
            "assets": [],
            "directions": {"CALL": 0, "PUT": 0},
            "method": "sem sinais resolvidos",
            "matches_evaluated_signals": None,
        }
    start = min(int(r["decision_ts"]) for r in resolved)
    end = max(int(r["decision_ts"]) for r in resolved)
    assets = sorted({r["asset"] for r in resolved})
    asset_set = set(assets)
    sample = [
        r for r in rows
        if r["asset"] in asset_set and start <= int(r["decision_ts"]) <= end
        and market_move(r) is not None
    ]
    by_asset: dict[str, list[int]] = {a: [] for a in assets}
    for r in sample:
        by_asset[r["asset"]].append(int(market_move(r)))
    values = []
    for r in resolved:
        moves = by_asset[r["asset"]]
        if not moves:
            continue
        wanted = 1 if int(r["direction"]) > 0 else -1
        values.append(sum(1 for m in moves if m == wanted) / len(moves))
    base = sum(values) / len(values) if values else None
    moves_all = [m for a in assets for m in by_asset[a]]
    return base, {
        "source": "combined_validation_records",
        "domain": resolved[0]["domain"],
        "timeframe": resolved[0]["timeframe"],
        "n": len(sample),
        "signals_n": len(resolved),
        "period": {"start_ms": start, "end_ms": end, "freeze_ms": freeze},
        "assets": assets,
        "directions": {
            "CALL": sum(1 for r in resolved if int(r["direction"]) > 0),
            "PUT": sum(1 for r in resolved if int(r["direction"]) < 0),
        },
        "market_moves": {
            "UP": sum(1 for m in moves_all if m > 0),
            "DOWN": sum(1 for m in moves_all if m < 0),
            "TIE": sum(1 for m in moves_all if m == 0),
        },
        "by_asset_n": {a: len(by_asset[a]) for a in assets},
        "method": (
            "Para cada ativo, frequência de alta ou de baixa nos candles resolvidos do mesmo período; "
            "média sobre os sinais resolvidos conforme o ativo e a direção de cada sinal. "
            "Empate não favorece CALL nem PUT."
        ),
        "matches_evaluated_signals": True,
    }


def _empty() -> dict:
    return {
        "decisions": 0, "signals": 0, "resolved": 0, "pending": 0,
        "rejections": 0, "wins": 0, "losses": 0, "ties": 0, "accuracy": None,
    }


def _add(item: dict, direction: int, move: int | None, rejection: bool = False) -> None:
    item["decisions"] += 1
    if direction == 0 or rejection:
        item["rejections"] += 1
        return
    item["signals"] += 1
    if move is None:
        item["pending"] += 1
    else:
        item["resolved"] += 1
        if move == 0:
            item["ties"] += 1
        elif move == direction:
            item["wins"] += 1
        else:
            item["losses"] += 1


def _finish(item: dict) -> dict:
    item["accuracy"] = round(item["wins"] / item["resolved"], 4) if item["resolved"] else None
    return item


def _component(name: str, index: int, raw: str | None, r: Any, version: str) -> dict:
    try:
        value = int(raw) if raw is not None else None
    except (TypeError, ValueError):
        value = None
    if value in (-1, 1):
        state, reason = "signal", "sinal"
    elif value == 0:
        state, reason = "rejection", "sem sinal"
    else:
        state, reason = "inconclusive", "saida ausente ou invalida"
    return {
        "component_id": f"c{index + 1:02d}:{name}",
        "name": NAMES.get(name, name),
        "key": name,
        "version": version,
        "output": value,
        "direction": direction_name(value) if value is not None else "NONE",
        "state": state,
        "reason": reason,
        "decision_ts": int(r["decision_ts"]),
        "parent_prediction_id": r["record_id"],
    }


def audit(engine: Any, now_ms: int, freeze: int | None, digest: str) -> dict:
    from app import method_discovery as md
    from app.combined_validation import MODEL_VERSION, NEW_TOOLS

    conn = engine._conn
    rows = conn.execute(
        """SELECT * FROM combined_validation_records
           WHERE model_version=? ORDER BY rowid""",
        (MODEL_VERSION,),
    ).fetchall()
    names = list(md.COMBINED_FEATURES)
    components = []
    tool_stats: dict[str, dict] = {}
    for j, name in enumerate(names):
        components.append({
            "component_id": f"c{j + 1:02d}:{name}",
            "name": NAMES.get(name, name),
            "key": name,
            "version": MODEL_VERSION,
            "recorded": 0,
            "signal": 0,
            "rejection": 0,
            "inconclusive": 0,
            "CALL": 0,
            "PUT": 0,
            "reasons": {},
            "last_decision_ts": None,
            "last_parent_prediction_id": None,
        })

    def new_tool() -> dict:
        return {"total": _empty(), "by_asset": {}, "by_timeframe": {}, "by_direction": {}, "by_domain": {}}

    isolated = {tool: new_tool() for tool in NEW_TOOLS if tool != "combined_tools"}
    derived = {tool: new_tool() for tool in NEW_TOOLS if tool != "combined_tools"}

    def add(group: dict, asset: str, domain: str, interval: str, direction: int, move: int | None, rejected=False):
        cell = f"{domain}:{interval}"
        _add(group["total"], direction, move, rejected)
        _add(group["by_asset"].setdefault(asset, _empty()), direction, move, rejected)
        _add(group["by_timeframe"].setdefault(cell, _empty()), direction, move, rejected)
        _add(group["by_domain"].setdefault(domain, _empty()), direction, move, rejected)
        if direction != 0 and not rejected:
            _add(group["by_direction"].setdefault(cell + ":" + direction_name(direction), _empty()), direction, move)

    def finish(group: dict) -> dict:
        _finish(group["total"])
        for section in ("by_asset", "by_timeframe", "by_direction", "by_domain"):
            for value in group[section].values():
                _finish(value)
        return group

    for r in rows:
        parts = str(r["components"] or "").split(",")
        move = market_move(r)
        for j, name in enumerate(names):
            c = _component(name, j, parts[j] if j < len(parts) else None, r, MODEL_VERSION)
            summary = components[j]
            summary["recorded"] += 1
            summary[c["state"]] += 1
            if c["direction"] in ("CALL", "PUT"):
                summary[c["direction"]] += 1
            summary["reasons"][c["reason"]] = summary["reasons"].get(c["reason"], 0) + 1
            summary["last_decision_ts"] = c["decision_ts"]
            summary["last_parent_prediction_id"] = c["parent_prediction_id"]
            if name in derived:
                value = c["output"] if c["output"] in (-1, 1) else 0
                add(derived[name], r["asset"], r["domain"], r["timeframe"], int(value), move)

    examples = []
    for interval in ("5m", "15m", "30m"):
        for domain in ("XGLOBAL_OTC", "XGLOBAL_REAL"):
            latest = next((r for r in reversed(rows) if r["domain"] == domain and r["timeframe"] == interval), None)
            if latest is None:
                continue
            parts = str(latest["components"] or "").split(",")
            examples.append({
                "parent_prediction_id": latest["record_id"],
                "asset": latest["asset"],
                "domain": domain,
                "timeframe": interval,
                "decision_ts": int(latest["decision_ts"]),
                "written_at_ms": int(latest["written_at_ms"]),
                "direction": direction_name(int(latest["direction"])),
                "components": [
                    _component(name, j, parts[j] if j < len(parts) else None, latest, MODEL_VERSION)
                    for j, name in enumerate(names)
                ],
            })
            break  # one recent example per timeframe; keep the report compact

    cols = {r[1] for r in conn.execute("PRAGMA table_info(discovery_variants)")}
    variants = conn.execute("SELECT * FROM discovery_variants").fetchall() if "cohort" in cols else []
    by_id = {v["id"]: v for v in conn.execute("SELECT id, family, domain, interval FROM discovery_variants")}
    cumulative_abst: dict[str, dict[str, int]] = {tool: {} for tool in isolated}
    for a in conn.execute(
        """SELECT v.family, a.reason, SUM(a.n) AS n
           FROM abstention_counts a JOIN discovery_variants v ON v.id=a.model_id
           WHERE COALESCE(v.cohort,'core') IN ('classic_tools','frozen_combined')
           GROUP BY v.family, a.reason"""
    ) if "cohort" in cols else []:
        if a["family"] in cumulative_abst:
            cumulative_abst[a["family"]][a["reason"]] = int(a["n"])

    for p in conn.execute("SELECT * FROM prediction_ledger WHERE legacy=0"):
        v = by_id.get(p["model_id"])
        if v is None or v["family"] not in isolated:
            continue
        if freeze is not None and int(p["decision_ts"]) <= freeze:
            continue
        direction = 1 if int(p["direction"]) > 0 else -1 if int(p["direction"]) < 0 else 0
        move = None
        if p["state"] == "SETTLED":
            if p["outcome"] == "TIE" or int(p["tie"] or 0) == 1:
                move = 0
            elif p["outcome"] == "WIN":
                move = direction
            elif p["outcome"] == "LOSS":
                move = -direction
        add(isolated[v["family"]], p["asset"], p["domain"], p["timeframe"], direction, move)

    for tool in isolated:
        slots = [
            {"id": v["id"], "domain": v["domain"], "timeframe": v["interval"], "active": bool(v["active"])}
            for v in variants if v["family"] == tool
        ]
        total = isolated[tool]["total"]
        d = derived[tool]["total"]
        reason = None
        if total["signals"] == 0:
            if not slots:
                reason = "ferramenta sem vaga registrada"
            elif not any(s["active"] for s in slots):
                reason = "vagas da ferramenta inativas"
            elif d["decisions"] == 0:
                reason = "ainda sem candles avaliados depois do congelamento"
            elif d["signals"] == 0:
                reason = "sem sinal: nenhum dos candles avaliados pelo modelo combinado produziu saída nesta ferramenta"
            else:
                where = ", ".join(f"{s['domain']}:{s['timeframe']}" for s in slots if s["active"])
                reason = (
                    f"sem sinal registrado na vaga isolada ({where}); "
                    f"a mesma ferramenta produziu {d['signals']} saídas considerando todas as células do modelo combinado"
                )
        tool_stats[tool] = {
            "name": NAMES.get(tool, tool),
            "slots": slots,
            "isolated_after_freeze": finish(isolated[tool]),
            "isolated_rejections_cumulative": {
                "scope": "desde a criação da vaga; o contador isolado não guarda horário",
                "count": sum(cumulative_abst[tool].values()),
                "reasons": cumulative_abst[tool],
            },
            "component_after_freeze": finish(derived[tool]),
            "no_trades_reason": reason,
        }

    checks: dict[str, dict] = {
        key: {"count": 0, "examples": []}
        for key in (
            "unresolved_predictions", "overdue_unresolved", "orphan_outcomes", "missing_id",
            "wrong_asset", "wrong_timeframe", "resolved_before_expiry", "out_of_order",
            "mismatched_hashes",
        )
    }

    def flag(key: str, example: dict) -> None:
        checks[key]["count"] += 1
        if len(checks[key]["examples"]) < 3:
            checks[key]["examples"].append(example)

    last_by_series: dict[tuple, int] = {}
    last_written = None
    all_rows = conn.execute("SELECT * FROM combined_validation_records ORDER BY rowid").fetchall()
    for r in all_rows:
        rid = r["record_id"]
        ex = {"record_id": rid, "asset": r["asset"], "domain": r["domain"], "timeframe": r["timeframe"]}
        if not rid or not r["model_id"]:
            flag("missing_id", ex)
        interval = r["timeframe"]
        step = md.STEP_MS.get(interval)
        if int(r["signal"] or 0) == 1 and r["state"] != "SETTLED":
            flag("unresolved_predictions", ex)
            if step is not None and now_ms > int(r["expiry_ts"] or 0) + 2 * step:
                flag("overdue_unresolved", ex)
        v = by_id.get(r["model_id"])
        has_outcome = r["outcome"] is not None or r["state"] == "SETTLED"
        if has_outcome and (
            v is None or r["outcome"] is None or r["settled_at_ms"] is None
            or rid != f"{r['model_version']}:{r['asset']}:{interval}:{r['decision_ts']}"
        ):
            flag("orphan_outcomes", ex)
        expected_assets = md.OTC_ASSETS if r["domain"] == "XGLOBAL_OTC" else md.REAL_ASSETS if r["domain"] == "XGLOBAL_REAL" else ()
        if r["asset"] not in expected_assets or (v is not None and v["domain"] != r["domain"]):
            flag("wrong_asset", ex)
        if (
            step is None
            or (v is not None and v["interval"] != interval)
            or int(r["expiry_ts"] or 0) - int(r["decision_ts"] or 0) != step
        ):
            flag("wrong_timeframe", ex)
        if has_outcome and r["settled_at_ms"] is not None:
            actual_start = r["entry_open_ts"] if r["entry_open_ts"] is not None else r["entry_ts"]
            actual_end = int(actual_start) + step if actual_start is not None and step is not None else r["expiry_ts"]
            if actual_end is not None and int(r["settled_at_ms"]) < int(actual_end):
                flag("resolved_before_expiry", {**ex, "settled_at_ms": r["settled_at_ms"], "expiry_ms": actual_end})
        series = (r["asset"], r["domain"], interval, r["model_version"])
        decision = int(r["decision_ts"] or 0)
        written = int(r["written_at_ms"] or 0)
        if (
            (series in last_by_series and decision <= last_by_series[series])
            or (last_written is not None and written < last_written)
            or written < decision
        ):
            flag("out_of_order", {**ex, "decision_ts": decision, "written_at_ms": written})
        last_by_series[series] = decision
        last_written = written
        if r["model_hash"] != digest or r["model_version"] != MODEL_VERSION:
            flag("mismatched_hashes", {**ex, "model_hash": r["model_hash"], "model_version": r["model_version"]})

    for p in conn.execute(
        """SELECT p.prediction_id, p.model_id, p.asset, p.timeframe
           FROM prediction_ledger p
           WHERE (p.outcome IS NOT NULL OR p.state='SETTLED')
             AND NOT EXISTS (SELECT 1 FROM discovery_variants v WHERE v.id=p.model_id)"""
    ):
        flag("orphan_outcomes", {"ledger_prediction_id": p["prediction_id"], "asset": p["asset"], "timeframe": p["timeframe"]})
    for t in conn.execute(
        """SELECT t.candidate_id, t.symbol, t.interval FROM discovery_trades t
           WHERE NOT EXISTS (SELECT 1 FROM discovery_variants v WHERE v.id=t.candidate_id)"""
    ):
        flag("orphan_outcomes", {"trade_model_id": t["candidate_id"], "asset": t["symbol"], "timeframe": t["interval"]})

    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    slot_registry = [dict(r) for r in conn.execute("SELECT * FROM combined_validation_slots ORDER BY slot_key")] if "combined_validation_slots" in tables else []
    events = [dict(r) for r in conn.execute(
        "SELECT slot_key, model_id, event, reason, at_ms FROM combined_validation_slot_events ORDER BY event_id"
    )] if "combined_validation_slot_events" in tables else []
    event_counts: dict[str, int] = {}
    for e in events:
        event_counts[e["event"]] = event_counts.get(e["event"], 0) + 1

    return {
        "component_audit": {
            "source": "vetores já gravados em combined_validation_records",
            "summary": components,
            "recent_examples": examples,
        },
        "isolated_new_tools": tool_stats,
        "integrity_checks": checks,
        "slot_registry": slot_registry,
        "slot_events": {
            "counts": event_counts,
            "recent": events[-20:],
            "total": len(events),
        },
    }
