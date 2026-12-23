"""SQLite local. O resultado futuro não reescreve os dados da decisão."""

from __future__ import annotations

import json
import math
import os
import sqlite3
import tempfile
import threading
import time
from pathlib import Path

from .candles import Candle
from .safety import SafetyError, assert_candle_source


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init()

    def close(self) -> None:
        """Fecha a conexão SQLite após a parada dos componentes que a utilizam."""
        with self._lock:
            self._conn.close()

    def _init(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS candles (
              symbol TEXT NOT NULL,
              interval TEXT NOT NULL,
              open_time_ms INTEGER NOT NULL,
              open REAL NOT NULL,
              high REAL NOT NULL,
              low REAL NOT NULL,
              close REAL NOT NULL,
              volume REAL NOT NULL,
              source TEXT NOT NULL,
              received_at_ms INTEGER NOT NULL,
              complete INTEGER NOT NULL,
              integrity_ok INTEGER NOT NULL,
              content_sha256 TEXT NOT NULL,
              PRIMARY KEY (symbol, interval, open_time_ms)
            );
            CREATE TABLE IF NOT EXISTS decisions (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              decided_at_ms INTEGER NOT NULL,
              symbol TEXT NOT NULL,
              interval TEXT NOT NULL,
              horizon INTEGER NOT NULL,
              signal TEXT NOT NULL,
              p_up REAL,
              p_down REAL,
              confidence REAL,
              consensus REAL,
              regime TEXT,
              data_quality REAL,
              justification TEXT,
              model_version TEXT,
              features_json TEXT NOT NULL,
              votes_json TEXT NOT NULL,
              provenance TEXT NOT NULL,
              outcome TEXT,
              directional_result TEXT,
              resolved_at_ms INTEGER,
              close_at_decision REAL,
              close_at_horizon REAL
            );
            CREATE TABLE IF NOT EXISTS paper_account (
              id INTEGER PRIMARY KEY CHECK (id = 1),
              balance REAL NOT NULL,
              peak REAL NOT NULL,
              stake REAL NOT NULL,
              consecutive_losses INTEGER NOT NULL,
              status TEXT NOT NULL,
              wins INTEGER NOT NULL,
              losses INTEGER NOT NULL,
              ties INTEGER NOT NULL,
              hypothetical_payout REAL,
              day_key TEXT,
              day_pnl REAL NOT NULL,
              reserved REAL NOT NULL,
              exposure REAL NOT NULL,
              last_was_loss INTEGER NOT NULL,
              created_at_ms INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS paper_trades (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              decision_id INTEGER,
              symbol TEXT NOT NULL,
              direction TEXT NOT NULL,
              stake REAL NOT NULL,
              payout_source TEXT NOT NULL,
              payout_rate REAL,
              result TEXT,
              pnl REAL,
              balance_after REAL,
              opened_at_ms INTEGER NOT NULL,
              closed_at_ms INTEGER,
              horizon INTEGER NOT NULL,
              entry_close REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS audit (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              ts_ms INTEGER NOT NULL,
              kind TEXT NOT NULL,
              payload_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS model_versions (
              version TEXT PRIMARY KEY,
              role TEXT NOT NULL,
              parent_version TEXT,
              created_at_ms INTEGER NOT NULL,
              metrics_json TEXT NOT NULL,
              artifact_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS experimental_account (
              id INTEGER PRIMARY KEY CHECK (id = 1),
              balance REAL NOT NULL,
              stake REAL NOT NULL,
              wins INTEGER NOT NULL,
              losses INTEGER NOT NULL,
              ties INTEGER NOT NULL,
              status TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS experimental_trades (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              symbol TEXT NOT NULL,
              direction TEXT NOT NULL,
              stake REAL NOT NULL,
              payout_source TEXT NOT NULL,
              payout_rate REAL,
              result TEXT,
              pnl REAL,
              balance_after REAL,
              opened_at_ms INTEGER NOT NULL,
              closed_at_ms INTEGER,
              horizon INTEGER NOT NULL,
              entry_close REAL NOT NULL,
              interval TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS auto_mode (
              id INTEGER PRIMARY KEY CHECK (id = 1),
              enabled INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS auto_account (
              id INTEGER PRIMARY KEY CHECK (id = 1),
              balance REAL NOT NULL,
              peak REAL NOT NULL,
              stake REAL NOT NULL,
              wins INTEGER NOT NULL,
              losses INTEGER NOT NULL,
              ties INTEGER NOT NULL,
              status TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS auto_trades (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              symbol TEXT NOT NULL,
              direction TEXT NOT NULL,
              stake REAL NOT NULL,
              label TEXT NOT NULL,
              certified INTEGER NOT NULL,
              payout_source TEXT NOT NULL,
              payout_rate REAL,
              payout_label TEXT NOT NULL,
              result TEXT,
              pnl REAL,
              balance_after REAL,
              opened_at_ms INTEGER NOT NULL,
              closed_at_ms INTEGER,
              horizon INTEGER NOT NULL,
              entry_close REAL NOT NULL,
              interval TEXT NOT NULL,
              signal_source TEXT NOT NULL,
              feed_fresh INTEGER,
              exit_close REAL
            );
            CREATE TABLE IF NOT EXISTS auto_decisions (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              decided_at_ms INTEGER NOT NULL,
              symbol TEXT NOT NULL,
              p_up_1m REAL,
              p_up_5m REAL,
              p_up_15m REAL,
              p_up_30m REAL,
              chosen_expiry TEXT,
              action TEXT NOT NULL,
              direction TEXT,
              reason TEXT NOT NULL,
              entry_close REAL,
              result TEXT,
              trade_id INTEGER
            );
            CREATE TABLE IF NOT EXISTS evolution_versions (
              version TEXT PRIMARY KEY,
              parent_version TEXT,
              created_at_ms INTEGER NOT NULL,
              status TEXT NOT NULL,
              change_summary TEXT NOT NULL,
              reason TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS evolution_rules (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              rule_key TEXT NOT NULL,
              name TEXT NOT NULL,
              cause TEXT NOT NULL,
              rule_text TEXT NOT NULL,
              status TEXT NOT NULL,
              proposed_at_ms INTEGER NOT NULL,
              decided_at_ms INTEGER,
              symbol TEXT,
              expiry TEXT,
              trade_id INTEGER,
              what_happened TEXT,
              shadow_n INTEGER,
              blocked_losses INTEGER,
              blocked_wins INTEGER,
              ev_lower_bound REAL,
              reason TEXT
            );
            CREATE TABLE IF NOT EXISTS evolution_events (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              at_ms INTEGER NOT NULL,
              kind TEXT NOT NULL,
              version TEXT,
              detail TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS paper_sessions (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              started_at_ms INTEGER NOT NULL,
              archived_at_ms INTEGER,
              balance_start REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS learning_samples (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              trade_key TEXT NOT NULL UNIQUE,
              session_id INTEGER,
              recorded_at_ms INTEGER NOT NULL,
              symbol TEXT NOT NULL,
              expiry TEXT NOT NULL,
              method TEXT NOT NULL,
              direction TEXT NOT NULL,
              result TEXT NOT NULL,
              regime TEXT,
              pattern TEXT,
              context_key TEXT,
              reason TEXT,
              features_json TEXT NOT NULL,
              entry_close REAL NOT NULL,
              exit_close REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS decision_traces (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              decided_at_ms INTEGER NOT NULL,
              symbol TEXT NOT NULL,
              verdict TEXT NOT NULL,
              reason TEXT NOT NULL,
              trace_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS filter_observations (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              decided_at_ms INTEGER NOT NULL,
              bucket_ms INTEGER NOT NULL,
              symbol TEXT NOT NULL,
              timeframe TEXT NOT NULL,
              direction TEXT NOT NULL,
              stage TEXT NOT NULL,
              veto_reason TEXT,
              meta_label_score REAL,
              mtf_score REAL,
              regime_state TEXT,
              cert_positive INTEGER,
              cert_expectancy REAL,
              entry_close REAL NOT NULL,
              horizon INTEGER NOT NULL DEFAULT 1,
              due_at_ms INTEGER NOT NULL,
              trade_id INTEGER,
              settled_at_ms INTEGER,
              exit_close REAL,
              result TEXT,
              hypothetical_pnl REAL
            );
            CREATE UNIQUE INDEX IF NOT EXISTS idx_filter_obs_dedup
              ON filter_observations (symbol, timeframe, bucket_ms, stage);
            """
        )
        self._conn.commit()
        self._session_columns()
        self._decision_columns()
        self._auto_trade_columns()

    def _auto_trade_columns(self) -> None:
        """Preserva a evidência de frescor do feed no instante de entrada."""
        with self._lock:
            columns = {info["name"] for info in self._conn.execute("PRAGMA table_info(auto_trades)")}
            if "feed_fresh" not in columns:
                self._conn.execute("ALTER TABLE auto_trades ADD COLUMN feed_fresh INTEGER")
            self._conn.commit()

    def _decision_columns(self) -> None:
        """Migra o rótulo direcional sem alterar o resultado de movimento já armazenado."""
        with self._lock:
            columns = {info["name"] for info in self._conn.execute("PRAGMA table_info(decisions)")}
            if "directional_result" not in columns:
                self._conn.execute("ALTER TABLE decisions ADD COLUMN directional_result TEXT")
            self._conn.commit()

    def _session_columns(self) -> None:
        for table in ("auto_trades", "paper_trades", "experimental_trades", "auto_decisions"):
            columns = {info["name"] for info in self._conn.execute(f"PRAGMA table_info({table})")}
            if "session_id" not in columns:
                self._conn.execute(f"ALTER TABLE {table} ADD COLUMN session_id INTEGER")
        self._conn.commit()


    def iter_diagnostic_export(self):
        """Exporta um snapshot consistente sem bloquear gravações durante o download.

        O lock protege somente a cópia SQLite. A serialização e o streaming leem
        um arquivo temporário independente, que é fechado e removido ao terminar.
        """
        tables = (
            "candles",
            "decisions",
            "paper_account",
            "paper_trades",
            "audit",
            "model_versions",
            "experimental_account",
            "experimental_trades",
            "auto_mode",
            "auto_account",
            "auto_trades",
            "auto_decisions",
            "evolution_versions",
            "evolution_rules",
            "evolution_events",
            "paper_sessions",
            "learning_samples",
            "decision_traces",
            "filter_observations",
        )
        fd, snapshot_path = tempfile.mkstemp(prefix="titan-diagnostics-", suffix=".sqlite3")
        os.close(fd)
        snapshot = None
        try:
            # A cópia é consistente; o lock não acompanha a transmissão HTTP.
            with self._lock:
                target = sqlite3.connect(snapshot_path)
                try:
                    self._conn.backup(target)
                finally:
                    target.close()

            snapshot = sqlite3.connect(f"file:{snapshot_path}?mode=ro", uri=True, check_same_thread=False)
            snapshot.row_factory = sqlite3.Row

            yield '{"schema_version":1,"tables":{'
            for index, table in enumerate(tables):
                if index:
                    yield ","
                yield json.dumps(table) + ':{ "row_count":'
                count = int(snapshot.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
                yield str(count) + ',"rows":['
                cursor = snapshot.execute(f'SELECT * FROM "{table}" ORDER BY rowid')
                first = True
                for row in cursor:
                    if not first:
                        yield ","
                    first = False
                    yield json.dumps(dict(row), ensure_ascii=False, separators=(",", ":"), default=str)
                yield "]}"
            yield "}}"
        finally:
            if snapshot is not None:
                snapshot.close()
            try:
                os.unlink(snapshot_path)
            except FileNotFoundError:
                pass

    def insert_candle(self, candle: Candle) -> bool:
        assert_candle_source(candle.source)
        if not candle.integrity_ok or not candle.complete:
            return False
        with self._lock:
            try:
                self._conn.execute(
                    """INSERT INTO candles VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        candle.symbol,
                        candle.interval,
                        candle.open_time_ms,
                        candle.open,
                        candle.high,
                        candle.low,
                        candle.close,
                        candle.volume,
                        candle.source,
                        candle.received_at_ms,
                        1,
                        1,
                        candle.content_sha256(),
                    ),
                )
                self._conn.commit()
                return True
            except sqlite3.IntegrityError:
                return False

    def candle_tip(self, symbol: str, interval: str = "1m") -> tuple[int, int]:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*), COALESCE(MAX(open_time_ms), 0) FROM candles WHERE symbol=? AND interval=?",
                (symbol, interval),
            ).fetchone()
        return int(row[0]), int(row[1])

    def recent_candles(self, symbol: str, interval: str, limit: int) -> list[dict]:
        """Retorna somente a cauda cronológica necessária para validar continuidade."""
        with self._lock:
            rows = self._conn.execute(
                """SELECT * FROM candles WHERE symbol=? AND interval=?
                   ORDER BY open_time_ms DESC LIMIT ?""",
                (symbol, interval, max(0, int(limit))),
            ).fetchall()
        return [dict(row) for row in reversed(rows)]

    def candles(self, symbol: str, interval: str, day: str | None = None) -> list[dict]:
        from .candles import session_day

        with self._lock:
            rows = self._conn.execute(
                """SELECT * FROM candles WHERE symbol=? AND interval=? ORDER BY open_time_ms""",
                (symbol, interval),
            ).fetchall()
        out = [dict(row) for row in rows]
        if day:
            out = [row for row in out if session_day(row["open_time_ms"]) == day]
        return out

    def add_decision(self, payload: dict) -> int:
        with self._lock:
            cur = self._conn.execute(
                """INSERT INTO decisions (
                    decided_at_ms, symbol, interval, horizon, signal, p_up, p_down,
                    confidence, consensus, regime, data_quality, justification,
                    model_version, features_json, votes_json, provenance, outcome,
                    close_at_decision
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    payload["decided_at_ms"],
                    payload["symbol"],
                    payload["interval"],
                    payload["horizon"],
                    payload["signal"],
                    payload.get("p_up"),
                    payload.get("p_down"),
                    payload.get("confidence"),
                    payload.get("consensus"),
                    payload.get("regime"),
                    payload.get("data_quality"),
                    payload.get("justification"),
                    payload.get("model_version"),
                    json.dumps(payload.get("features") or {}, sort_keys=True),
                    json.dumps(payload.get("votes") or [], ensure_ascii=False),
                    payload.get("provenance") or "LIVE_WS",
                    "pending",
                    payload.get("close_at_decision"),
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def unlabeled_resolved_decisions(self, limit: int = 10_000) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                """SELECT * FROM decisions
                   WHERE directional_result IS NULL
                     AND outcome IS NOT NULL AND outcome <> 'pending'
                   ORDER BY id LIMIT ?""",
                (max(1, min(int(limit), 100_000)),),
            ).fetchall()
        return [dict(row) for row in rows]

    def set_directional_result(self, decision_id: int, directional_result: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                """UPDATE decisions SET directional_result=?
                   WHERE id=? AND directional_result IS NULL
                     AND outcome IS NOT NULL AND outcome <> 'pending'""",
                (directional_result, int(decision_id)),
            )
            self._conn.commit()
            return cur.rowcount == 1

    def resolve_decision(
        self,
        decision_id: int,
        outcome: str,
        close_at_horizon: float,
        resolved_at_ms: int,
        directional_result: str | None = None,
    ) -> bool:
        with self._lock:
            row = self._conn.execute("SELECT features_json, votes_json FROM decisions WHERE id=?", (decision_id,)).fetchone()
            if row is None:
                raise SafetyError("decisão inexistente")
            before = (row["features_json"], row["votes_json"])
            cur = self._conn.execute(
                """UPDATE decisions
                   SET outcome=?, directional_result=?, resolved_at_ms=?, close_at_horizon=?
                   WHERE id=? AND outcome='pending'""",
                (outcome, directional_result, resolved_at_ms, close_at_horizon, decision_id),
            )
            after = self._conn.execute(
                "SELECT features_json, votes_json FROM decisions WHERE id=?", (decision_id,)
            ).fetchone()
            if (after["features_json"], after["votes_json"]) != before:
                raise SafetyError("resolução alterou dados da decisão")
            self._conn.commit()
            return cur.rowcount == 1

    def recent_decisions(self, limit: int = 50) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM decisions ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]

    def ensure_account(self, balance: float = 20.0) -> None:
        with self._lock:
            row = self._conn.execute("SELECT id FROM paper_account WHERE id=1").fetchone()
            if row:
                return
            now = int(time.time() * 1000)
            self._conn.execute(
                """INSERT INTO paper_account (
                    id, balance, peak, stake, consecutive_losses, status, wins, losses, ties,
                    hypothetical_payout, day_key, day_pnl, reserved, exposure, last_was_loss, created_at_ms
                ) VALUES (1,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (balance, balance, 1.0, 0, "ATIVA", 0, 0, 0, None, None, 0.0, balance * 0.30, 0.0, 0, now),
            )
            self._conn.commit()

    def reset_simulation(self) -> dict:
        """Abre outra sessão paper em US$ 20. Não apaga trades, decisões, candles nem evolução."""
        return self.archive_and_open_session(int(time.time() * 1000))

    def current_session_id(self) -> int | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT id FROM paper_sessions WHERE archived_at_ms IS NULL ORDER BY id DESC LIMIT 1"
            ).fetchone()
        return None if row is None else int(row["id"])

    def archive_and_open_session(self, now_ms: int) -> dict:
        self.ensure_account()
        self.ensure_auto()
        self.ensure_experimental()
        payout = self.account().get("hypothetical_payout")
        with self._lock:
            current = self._conn.execute(
                "SELECT id FROM paper_sessions WHERE archived_at_ms IS NULL ORDER BY id DESC LIMIT 1"
            ).fetchone()
            current_id = None if current is None else int(current["id"])
            if current_id is None:
                pending = 0
                for table in ("auto_trades", "paper_trades", "experimental_trades"):
                    pending += int(self._conn.execute(f"SELECT COUNT(*) FROM {table} WHERE session_id IS NULL").fetchone()[0])
                if pending:
                    cur = self._conn.execute(
                        "INSERT INTO paper_sessions (started_at_ms, archived_at_ms, balance_start) VALUES (0, NULL, 20)"
                    )
                    current_id = int(cur.lastrowid)
            archived_id = None
            if current_id is not None:
                self._conn.execute("UPDATE paper_sessions SET archived_at_ms=? WHERE id=?", (int(now_ms), current_id))
                for table in ("auto_trades", "paper_trades", "experimental_trades", "auto_decisions"):
                    self._conn.execute(f"UPDATE {table} SET session_id=? WHERE session_id IS NULL", (current_id,))
                archived_id = current_id
            cur = self._conn.execute(
                "INSERT INTO paper_sessions (started_at_ms, archived_at_ms, balance_start) VALUES (?, NULL, 20)",
                (int(now_ms),),
            )
            new_id = int(cur.lastrowid)
            self._conn.execute(
                """UPDATE paper_account SET balance=20, peak=20, stake=1, consecutive_losses=0, status='ATIVA',
                   wins=0, losses=0, ties=0, day_key=NULL, day_pnl=0, reserved=6, exposure=0, last_was_loss=0,
                   hypothetical_payout=? WHERE id=1""",
                (payout,),
            )
            self._conn.execute(
                "UPDATE experimental_account SET balance=20, stake=0.4, wins=0, losses=0, ties=0, status='ATIVA' WHERE id=1"
            )
            self._conn.execute(
                "UPDATE auto_account SET balance=20, peak=20, stake=1, wins=0, losses=0, ties=0, status='ATIVA' WHERE id=1"
            )
            self._conn.commit()
        self.audit("paper_session", {"session_id": new_id, "archived_session_id": archived_id, "deleted": False})
        return {
            "session_id": new_id,
            "archived_session_id": archived_id,
            "deleted": False,
            "paper": self.account(),
            "experimental": self.experimental_account(),
            "auto": self.auto_account(),
        }

    def all_decisions(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM decisions ORDER BY decided_at_ms, id").fetchall()
        return [dict(row) for row in rows]

    def pending_decisions(self, symbol: str) -> list[dict]:
        """Retorna somente decisões ainda sem rótulo futuro para um ativo."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM decisions WHERE symbol=? AND outcome='pending' ORDER BY decided_at_ms, id",
                (str(symbol),),
            ).fetchall()
        return [dict(row) for row in rows]

    def candle_close_at(self, symbol: str, close_at_ms: int) -> dict | None:
        """Busca o candle M1 íntegro cujo fechamento coincide exatamente com o horário."""
        with self._lock:
            row = self._conn.execute(
                """SELECT * FROM candles
                   WHERE symbol=? AND interval='1m' AND complete=1 AND integrity_ok=1
                     AND open_time_ms + 60000 = ?
                   LIMIT 1""",
                (str(symbol), int(close_at_ms)),
            ).fetchone()
        return None if row is None else dict(row)

    def unrecorded_directional_learning_decisions(self, limit: int = 10_000) -> list[dict]:
        """Recupera rótulos direcionais cujo sample ainda não foi persistido."""
        with self._lock:
            rows = self._conn.execute(
                """SELECT d.* FROM decisions AS d
                   WHERE d.directional_result IN ('ACERTO', 'ERRO', 'EMPATE')
                     AND d.signal IN ('COMPRA', 'VENDA')
                     AND d.close_at_decision IS NOT NULL
                     AND d.close_at_horizon IS NOT NULL
                     AND NOT EXISTS (
                         SELECT 1 FROM learning_samples AS s
                         WHERE s.trade_key = 'decision:' || d.id
                     )
                   ORDER BY d.id LIMIT ?""",
                (max(1, min(int(limit), 100_000)),),
            ).fetchall()
        return [dict(row) for row in rows]

    def add_learning_sample(self, row: dict) -> bool:
        """Persiste somente rótulos direcionais coerentes com preços finitos e positivos."""
        try:
            direction = str(row.get("direction") or "").strip().upper()
            result = str(row.get("result") or "").strip().upper()
            trade_key = str(row.get("trade_key") or "").strip()
            symbol = str(row.get("symbol") or "").strip()
            expiry = str(row.get("expiry") or "1m").strip()
            expiry_parts = expiry.split(":")
            valid_expiry = (
                len(expiry_parts) in (1, 2)
                and expiry_parts[0] in ("1m", "5m", "15m", "30m", "1h")
                and (len(expiry_parts) == 1 or expiry_parts[1].isdigit() and int(expiry_parts[1]) > 0)
            )
            recorded_at_ms = int(row.get("recorded_at_ms") or 0)
            entry_close = float(row.get("entry_close"))
            exit_close = float(row.get("exit_close"))
            if (
                not trade_key or not symbol or recorded_at_ms <= 0
                or direction not in ("COMPRA", "VENDA")
                or result not in ("WIN", "LOSS", "TIE", "EMPATE")
                or not valid_expiry
                or not math.isfinite(entry_close) or not math.isfinite(exit_close)
                or entry_close <= 0.0 or exit_close <= 0.0
            ):
                return False
            expected_result = (
                ("EMPATE" if result == "EMPATE" else "TIE") if exit_close == entry_close
                else "WIN" if (
                    (direction == "COMPRA" and exit_close > entry_close)
                    or (direction == "VENDA" and exit_close < entry_close)
                )
                else "LOSS"
            )
            if result != expected_result:
                return False
            features = row.get("features") if isinstance(row.get("features"), str) else json.dumps(row.get("features") or {}, ensure_ascii=False, default=str)
            with self._lock:
                self._conn.execute(
                    """INSERT INTO learning_samples (
                        trade_key, session_id, recorded_at_ms, symbol, expiry, method, direction, result,
                        regime, pattern, context_key, reason, features_json, entry_close, exit_close
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        trade_key, row.get("session_id"), recorded_at_ms, symbol,
                        expiry, row.get("method") or "", direction, result,
                        row.get("regime"), row.get("pattern"), row.get("context_key"), row.get("reason"),
                        features, entry_close, exit_close,
                    ),
                )
                self._conn.commit()
            return True
        except (sqlite3.IntegrityError, KeyError, TypeError, ValueError, OverflowError):
            return False

    def learning_samples(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM learning_samples ORDER BY recorded_at_ms, id").fetchall()
        found = []
        for row in rows:
            item = dict(row)
            try:
                item["features"] = json.loads(item.get("features_json") or "{}")
            except json.JSONDecodeError:
                item["features"] = {}
            found.append(item)
        return found

    def account(self) -> dict:
        self.ensure_account()
        with self._lock:
            row = self._conn.execute("SELECT * FROM paper_account WHERE id=1").fetchone()
        return dict(row)

    def save_account(self, fields: dict) -> None:
        self.ensure_account()
        keys = [
            "balance", "peak", "stake", "consecutive_losses", "status", "wins", "losses",
            "ties", "hypothetical_payout", "day_key", "day_pnl", "reserved", "exposure", "last_was_loss",
        ]
        sets = ", ".join(f"{key}=?" for key in keys)
        with self._lock:
            self._conn.execute(
                f"UPDATE paper_account SET {sets} WHERE id=1",
                [fields.get(key) for key in keys],
            )
            self._conn.commit()

    def add_trade(self, trade: dict) -> int:
        with self._lock:
            cur = self._conn.execute(
                """INSERT INTO paper_trades (
                    decision_id, symbol, direction, stake, payout_source, payout_rate,
                    result, pnl, balance_after, opened_at_ms, closed_at_ms, horizon, entry_close
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    trade.get("decision_id"),
                    trade["symbol"],
                    trade["direction"],
                    trade["stake"],
                    trade["payout_source"],
                    trade.get("payout_rate"),
                    trade.get("result"),
                    trade.get("pnl"),
                    trade.get("balance_after"),
                    trade["opened_at_ms"],
                    trade.get("closed_at_ms"),
                    trade["horizon"],
                    trade["entry_close"],
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def open_trades(self) -> list[dict]:
        session_id = self.current_session_id()
        with self._lock:
            if session_id is None:
                rows = self._conn.execute("SELECT * FROM paper_trades WHERE result IS NULL ORDER BY id").fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM paper_trades WHERE result IS NULL AND session_id=? ORDER BY id",
                    (session_id,),
                ).fetchall()
        return [dict(row) for row in rows]

    def trades(self, limit: int = 100) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM paper_trades ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]

    def settle_trade(self, trade_id: int, result: str, pnl: float | None, balance_after: float, closed_at_ms: int) -> None:
        with self._lock:
            self._conn.execute(
                """UPDATE paper_trades SET result=?, pnl=?, balance_after=?, closed_at_ms=? WHERE id=?""",
                (result, pnl, balance_after, closed_at_ms, trade_id),
            )
            self._conn.commit()

    def recent_audit(self, kind: str | None = None, limit: int = 30) -> list[dict]:
        with self._lock:
            if kind:
                rows = self._conn.execute(
                    "SELECT * FROM audit WHERE kind=? ORDER BY id DESC LIMIT ?", (kind, limit)
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM audit ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        found = []
        for row in rows:
            item = dict(row)
            item["payload"] = json.loads(item["payload_json"])
            found.append(item)
        return found

    def ensure_auto(self) -> None:
        with self._lock:
            mode = self._conn.execute("SELECT id FROM auto_mode WHERE id=1").fetchone()
            if not mode:
                enabled = 1 if self._operar_default() else 0
                self._conn.execute("INSERT INTO auto_mode (id, enabled) VALUES (1, ?)", (enabled,))
            row = self._conn.execute("SELECT id FROM auto_account WHERE id=1").fetchone()
            if not row:
                self._conn.execute(
                    "INSERT INTO auto_account (id, balance, peak, stake, wins, losses, ties, status) VALUES (1, 20, 20, 1, 0, 0, 0, 'ATIVA')"
                )
            columns = {info["name"] for info in self._conn.execute("PRAGMA table_info(auto_trades)")}
            if "exit_close" not in columns:
                self._conn.execute("ALTER TABLE auto_trades ADD COLUMN exit_close REAL")
            mode_columns = {info["name"] for info in self._conn.execute("PRAGMA table_info(auto_mode)")}
            if "portfolio_mode" not in mode_columns:
                self._conn.execute("ALTER TABLE auto_mode ADD COLUMN portfolio_mode TEXT NOT NULL DEFAULT '10_ATIVOS'")
            self._conn.commit()

    def _operar_flag(self) -> Path:
        return self.path.parent / "operar.on"

    def _operar_default(self) -> bool:
        flag = self._operar_flag()
        if flag.exists():
            return flag.read_text(encoding="utf-8").strip().lower() in {"1", "on", "true", "yes"}
        return os.environ.get("TITAN_OPERAR", "").strip().lower() in {"1", "on", "true", "yes"}

    def _remember_operar(self, enabled: bool) -> None:
        self._operar_flag().write_text("1" if enabled else "0", encoding="utf-8")

    def auto_enabled(self) -> bool:
        self.ensure_auto()
        with self._lock:
            row = self._conn.execute("SELECT enabled FROM auto_mode WHERE id=1").fetchone()
        return bool(int(row["enabled"]))

    def set_auto_enabled(self, enabled: bool) -> None:
        self.ensure_auto()
        with self._lock:
            self._conn.execute("UPDATE auto_mode SET enabled=? WHERE id=1", (1 if enabled else 0,))
            self._conn.commit()
        self._remember_operar(bool(enabled))

    def auto_portfolio_mode(self) -> str:
        self.ensure_auto()
        with self._lock:
            row = self._conn.execute("SELECT portfolio_mode FROM auto_mode WHERE id=1").fetchone()
        raw = str(row["portfolio_mode"] if row and row["portfolio_mode"] else "10_ATIVOS").strip().upper()
        return raw if raw in ("SNIPER", "3_ATIVOS", "10_ATIVOS") else "10_ATIVOS"

    def set_auto_portfolio_mode(self, mode: str) -> None:
        normalized = str(mode or "").strip().upper()
        if normalized not in ("SNIPER", "3_ATIVOS", "10_ATIVOS"):
            raise ValueError("portfolio_mode inválido; use 'SNIPER', '3_ATIVOS' ou '10_ATIVOS'")
        self.ensure_auto()
        with self._lock:
            self._conn.execute("UPDATE auto_mode SET portfolio_mode=? WHERE id=1", (normalized,))
            self._conn.commit()

    def auto_account(self) -> dict:
        self.ensure_auto()
        with self._lock:
            row = self._conn.execute("SELECT * FROM auto_account WHERE id=1").fetchone()
        return dict(row)

    def save_auto_account(self, fields: dict) -> None:
        self.ensure_auto()
        with self._lock:
            self._conn.execute(
                "UPDATE auto_account SET balance=?, peak=?, stake=?, wins=?, losses=?, ties=?, status=? WHERE id=1",
                (
                    fields["balance"], fields["peak"], fields["stake"], fields["wins"],
                    fields["losses"], fields["ties"], fields["status"],
                ),
            )
            self._conn.commit()

    def add_auto_trade(self, trade: dict) -> int:
        self.ensure_auto()
        session_id = trade.get("session_id")
        if session_id is None:
            session_id = self.current_session_id()
        with self._lock:
            cur = self._conn.execute(
                """INSERT INTO auto_trades (
                    symbol, direction, stake, label, certified, payout_source, payout_rate, payout_label,
                    result, pnl, balance_after, opened_at_ms, closed_at_ms, horizon, entry_close, interval, signal_source, session_id, feed_fresh
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    trade["symbol"], trade["direction"], trade["stake"], trade["label"],
                    1 if trade.get("certified") else 0, trade["payout_source"], trade.get("payout_rate"),
                    trade["payout_label"], trade.get("result"), trade.get("pnl"), trade.get("balance_after"),
                    trade["opened_at_ms"], trade.get("closed_at_ms"), trade["horizon"], trade["entry_close"],
                    trade["interval"], trade["signal_source"], session_id,
                    None if trade.get("feed_fresh") is None else (1 if bool(trade.get("feed_fresh")) else 0),
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def open_auto_trades(self) -> list[dict]:
        self.ensure_auto()
        session_id = self.current_session_id()
        with self._lock:
            if session_id is None:
                rows = self._conn.execute("SELECT * FROM auto_trades WHERE result IS NULL ORDER BY id").fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM auto_trades WHERE result IS NULL AND session_id=? ORDER BY id",
                    (session_id,),
                ).fetchall()
        return [dict(row) for row in rows]

    def auto_trades(self, limit: int = 80) -> list[dict]:
        self.ensure_auto()
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM auto_trades ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]

    def cancel_open_auto_trades(self) -> list[dict]:
        self.ensure_auto()
        with self._lock:
            rows = self._conn.execute("SELECT * FROM auto_trades WHERE result IS NULL ORDER BY id").fetchall()
            canceled = [dict(row) for row in rows]
            if canceled:
                self._conn.execute("DELETE FROM auto_trades WHERE result IS NULL")
                self._conn.commit()
        return canceled

    def settle_auto_trade(
        self,
        trade_id: int,
        result: str,
        pnl: float | None,
        balance_after: float,
        closed_at_ms: int,
        exit_close: float | None = None,
    ) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE auto_trades SET result=?, pnl=?, balance_after=?, closed_at_ms=?, exit_close=? WHERE id=?",
                (result, pnl, balance_after, closed_at_ms, exit_close, trade_id),
            )
            self._conn.commit()

    def add_auto_decision(self, row: dict) -> int:
        with self._lock:
            cur = self._conn.execute(
                """INSERT INTO auto_decisions (
                    decided_at_ms, symbol, p_up_1m, p_up_5m, p_up_15m, p_up_30m,
                    chosen_expiry, action, direction, reason, entry_close, result, trade_id
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    int(row["decided_at_ms"]),
                    row["symbol"],
                    row.get("p_up_1m"),
                    row.get("p_up_5m"),
                    row.get("p_up_15m"),
                    row.get("p_up_30m"),
                    row.get("chosen_expiry"),
                    row["action"],
                    row.get("direction"),
                    row.get("reason") or "",
                    row.get("entry_close"),
                    row.get("result"),
                    row.get("trade_id"),
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def add_evolution_version(self, row: dict) -> None:
        with self._lock:
            self._conn.execute(
                """INSERT OR REPLACE INTO evolution_versions
                   (version, parent_version, created_at_ms, status, change_summary, reason)
                   VALUES (?,?,?,?,?,?)""",
                (
                    row["version"], row.get("parent_version"), int(row["created_at_ms"]),
                    row["status"], row["change_summary"], row["reason"],
                ),
            )
            self._conn.commit()

    def evolution_versions(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM evolution_versions ORDER BY created_at_ms, version").fetchall()
        return [dict(row) for row in rows]

    def set_evolution_status(self, version: str, status: str) -> None:
        with self._lock:
            self._conn.execute("UPDATE evolution_versions SET status=? WHERE version=?", (status, version))
            self._conn.commit()

    def add_evolution_rule(self, row: dict) -> int:
        with self._lock:
            cur = self._conn.execute(
                """INSERT INTO evolution_rules (
                    rule_key, name, cause, rule_text, status, proposed_at_ms, decided_at_ms,
                    symbol, expiry, trade_id, what_happened, shadow_n, blocked_losses, blocked_wins,
                    ev_lower_bound, reason
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    row["rule_key"], row["name"], row["cause"], row["rule_text"], row["status"],
                    int(row["proposed_at_ms"]), row.get("decided_at_ms"), row.get("symbol"),
                    row.get("expiry"), row.get("trade_id"), row.get("what_happened"),
                    row.get("shadow_n"), row.get("blocked_losses"), row.get("blocked_wins"),
                    row.get("ev_lower_bound"), row.get("reason"),
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def evolution_rules(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM evolution_rules ORDER BY id").fetchall()
        return [dict(row) for row in rows]

    def update_evolution_rule(self, rule_id: int, fields: dict) -> None:
        allowed = ("status", "decided_at_ms", "shadow_n", "blocked_losses", "blocked_wins", "ev_lower_bound", "reason")
        sets = []
        values = []
        for key in allowed:
            if key in fields:
                sets.append(f"{key}=?")
                values.append(fields[key])
        if not sets:
            return
        values.append(int(rule_id))
        with self._lock:
            self._conn.execute(f"UPDATE evolution_rules SET {', '.join(sets)} WHERE id=?", values)
            self._conn.commit()

    def add_evolution_event(self, row: dict) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO evolution_events (at_ms, kind, version, detail) VALUES (?,?,?,?)",
                (int(row["at_ms"]), row["kind"], row.get("version"), row["detail"]),
            )
            self._conn.commit()

    def evolution_events(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM evolution_events ORDER BY id").fetchall()
        return [dict(row) for row in rows]

    def current_session(self) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM paper_sessions WHERE archived_at_ms IS NULL ORDER BY id DESC LIMIT 1"
            ).fetchone()
        return None if row is None else dict(row)

    def add_trace(self, row: dict) -> int:
        with self._lock:
            cur = self._conn.execute(
                """INSERT INTO decision_traces (decided_at_ms, symbol, verdict, reason, trace_json)
                   VALUES (?,?,?,?,?)""",
                (
                    int(row["decided_at_ms"]),
                    row["symbol"],
                    row.get("verdict") or "AGUARDAR",
                    row.get("reason") or "",
                    json.dumps(row.get("trace") or {}, ensure_ascii=False),
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def recent_traces(self, limit: int = 20) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM decision_traces ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        found = []
        for row in rows:
            item = dict(row)
            try:
                item["trace"] = json.loads(item.get("trace_json") or "{}")
            except json.JSONDecodeError:
                item["trace"] = {}
            found.append(item)
        return found

    def recent_auto_decisions(self, limit: int = 40) -> list[dict]:
        self.ensure_auto()
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM auto_decisions ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [dict(row) for row in rows]

    def auto_decisions(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM auto_decisions ORDER BY id"
            ).fetchall()
        return [dict(row) for row in rows]

    def settled_auto_trades(self) -> list[dict]:
        self.ensure_auto()
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM auto_trades WHERE result IS NOT NULL ORDER BY closed_at_ms, id"
            ).fetchall()
        return [dict(row) for row in rows]

    def audit(self, kind: str, payload: dict) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO audit (ts_ms, kind, payload_json) VALUES (?,?,?)",
                (int(time.time() * 1000), kind, json.dumps(payload, ensure_ascii=False, default=str)),
            )
            self._conn.commit()

    def save_version(self, version: str, role: str, parent: str | None, metrics: dict, artifact: dict) -> None:
        with self._lock:
            self._conn.execute(
                """INSERT OR REPLACE INTO model_versions VALUES (?,?,?,?,?,?)""",
                (
                    version,
                    role,
                    parent,
                    int(time.time() * 1000),
                    json.dumps(metrics, ensure_ascii=False, default=str),
                    json.dumps(artifact, ensure_ascii=False, default=str),
                ),
            )
            self._conn.commit()

    def ensure_experimental(self) -> None:
        with self._lock:
            row = self._conn.execute("SELECT id FROM experimental_account WHERE id=1").fetchone()
            if row:
                return
            self._conn.execute(
                "INSERT INTO experimental_account VALUES (1, ?, ?, 0, 0, 0, 'ATIVA')",
                (20.0, 0.40),
            )
            self._conn.commit()

    def experimental_account(self) -> dict:
        self.ensure_experimental()
        with self._lock:
            row = self._conn.execute("SELECT * FROM experimental_account WHERE id=1").fetchone()
        return dict(row)

    def save_experimental_account(self, fields: dict) -> None:
        self.ensure_experimental()
        with self._lock:
            self._conn.execute(
                "UPDATE experimental_account SET balance=?, stake=?, wins=?, losses=?, ties=?, status=? WHERE id=1",
                (fields["balance"], fields["stake"], fields["wins"], fields["losses"], fields["ties"], fields["status"]),
            )
            self._conn.commit()

    def add_experimental_trade(self, trade: dict) -> int:
        with self._lock:
            cur = self._conn.execute(
                """INSERT INTO experimental_trades (
                    symbol, direction, stake, payout_source, payout_rate, result, pnl, balance_after,
                    opened_at_ms, closed_at_ms, horizon, entry_close, interval
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    trade["symbol"], trade["direction"], trade["stake"], trade["payout_source"],
                    trade.get("payout_rate"), trade.get("result"), trade.get("pnl"), trade.get("balance_after"),
                    trade["opened_at_ms"], trade.get("closed_at_ms"), trade["horizon"], trade["entry_close"],
                    trade["interval"],
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def open_experimental(self) -> list[dict]:
        session_id = self.current_session_id()
        with self._lock:
            if session_id is None:
                rows = self._conn.execute("SELECT * FROM experimental_trades WHERE result IS NULL ORDER BY id").fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM experimental_trades WHERE result IS NULL AND session_id=? ORDER BY id",
                    (session_id,),
                ).fetchall()
        return [dict(row) for row in rows]

    def experimental_trades(self, limit: int = 80) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM experimental_trades ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]

    def settle_experimental(self, trade_id: int, result: str, pnl: float | None, balance_after: float, closed_at_ms: int) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE experimental_trades SET result=?, pnl=?, balance_after=?, closed_at_ms=? WHERE id=?",
                (result, pnl, balance_after, closed_at_ms, trade_id),
            )
            self._conn.commit()

    def versions(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT version, role, parent_version, created_at_ms, metrics_json FROM model_versions ORDER BY created_at_ms"
            ).fetchall()
        return [dict(row) for row in rows]

    def add_filter_observation(self, row: dict) -> int | None:
        with self._lock:
            cur = self._conn.execute(
                """INSERT OR IGNORE INTO filter_observations (
                    decided_at_ms, bucket_ms, symbol, timeframe, direction, stage, veto_reason,
                    meta_label_score, mtf_score, regime_state, cert_positive, cert_expectancy,
                    entry_close, horizon, due_at_ms, trade_id
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    int(row["decided_at_ms"]),
                    int(row["bucket_ms"]),
                    str(row["symbol"]),
                    str(row["timeframe"]),
                    str(row["direction"]),
                    str(row["stage"]),
                    row.get("veto_reason"),
                    None if row.get("meta_label_score") is None else float(row["meta_label_score"]),
                    None if row.get("mtf_score") is None else float(row["mtf_score"]),
                    row.get("regime_state"),
                    row.get("cert_positive"),
                    None if row.get("cert_expectancy") is None else float(row["cert_expectancy"]),
                    float(row["entry_close"]),
                    int(row.get("horizon") or 1),
                    int(row["due_at_ms"]),
                    None if row.get("trade_id") is None else int(row["trade_id"]),
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid) if cur.rowcount else None

    def open_filter_observations(self, symbol: str | None = None) -> list[dict]:
        with self._lock:
            if symbol:
                rows = self._conn.execute(
                    "SELECT * FROM filter_observations WHERE result IS NULL AND symbol=? ORDER BY id",
                    (symbol,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM filter_observations WHERE result IS NULL ORDER BY id"
                ).fetchall()
        return [dict(row) for row in rows]

    def settle_filter_observation(
        self,
        obs_id: int,
        *,
        result: str,
        hypothetical_pnl: float,
        settled_at_ms: int,
        exit_close: float,
    ) -> None:
        with self._lock:
            self._conn.execute(
                """UPDATE filter_observations
                   SET result=?, hypothetical_pnl=?, settled_at_ms=?, exit_close=?
                   WHERE id=? AND result IS NULL""",
                (result, float(hypothetical_pnl), int(settled_at_ms), float(exit_close), int(obs_id)),
            )
            self._conn.commit()

    def filter_observations(self, limit: int = 2000) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM filter_observations ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [dict(row) for row in rows]
