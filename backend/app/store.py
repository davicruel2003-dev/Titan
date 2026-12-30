"""SQLite local. O resultado futuro não reescreve os dados da decisão."""

from __future__ import annotations

import json
import logging
import math
import os
import sqlite3
import tempfile
import threading
import time
from numbers import Integral
from pathlib import Path

from .candles import Candle
from .collection_gate import IngestionType, ensure_provenance_table, get_candle_provenance, record_provenance_in_tx
from .safety import ASSETS, SafetyError, assert_candle_source


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        # WAL permite snapshots consistentes sem bloquear leitores; FULL pede
        # sincronização durável dos commits no arquivo local disponível.
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=FULL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conflict_audit_keys: set[str] | None = None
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
              exit_close REAL,
              status TEXT NOT NULL DEFAULT 'OPEN'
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
        ensure_provenance_table(self._conn)
        self._conn.commit()
        self._session_columns()

    def _session_columns(self) -> None:
        for table in ("auto_trades", "paper_trades", "experimental_trades", "auto_decisions"):
            columns = {info["name"] for info in self._conn.execute(f"PRAGMA table_info({table})")}
            if "session_id" not in columns:
                self._conn.execute(f"ALTER TABLE {table} ADD COLUMN session_id INTEGER")
        columns = {info["name"] for info in self._conn.execute("PRAGMA table_info(auto_trades)")}
        if "status" not in columns:
            self._conn.execute("ALTER TABLE auto_trades ADD COLUMN status TEXT NOT NULL DEFAULT 'OPEN'")
        self._conn.execute("UPDATE auto_trades SET status=CASE WHEN result IS NULL THEN 'OPEN' ELSE 'SETTLED' END WHERE status='OPEN' AND result IS NOT NULL")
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

            yield '{"schema_version":2,"tables":{'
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

    def insert_candle(
        self,
        candle: Candle,
        *,
        authorization_id: str = "INTERNAL_LOCAL",
        ingest_path: str = "store.insert_candle",
        ingestion_type: IngestionType | str = IngestionType.TITAN_COLLECTION,
    ) -> bool:
        assert_candle_source(candle.source)
        if not candle.integrity_ok or not candle.complete:
            return False
        sha = candle.content_sha256()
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
                        sha,
                    ),
                )
                record_provenance_in_tx(
                    self._conn,
                    candle_table="candles",
                    symbol=candle.symbol,
                    interval=candle.interval,
                    open_time_ms=candle.open_time_ms,
                    content_sha256=sha,
                    source=candle.source,
                    received_at_ms=candle.received_at_ms,
                    authorization_id=authorization_id,
                    ingest_path=ingest_path,
                    ingestion_type=ingestion_type,
                )
                self._conn.commit()
                return True
            except sqlite3.IntegrityError:
                existing = self._conn.execute(
                    """SELECT * FROM candles
                       WHERE symbol=? AND interval=? AND open_time_ms=?""",
                    (candle.symbol, candle.interval, candle.open_time_ms),
                ).fetchone()
                incoming_hash = candle.content_sha256()
                existing_candle = None
                if existing is not None:
                    existing_candle = Candle(
                        symbol=existing["symbol"],
                        interval=existing["interval"],
                        open_time_ms=int(existing["open_time_ms"]),
                        open=float(existing["open"]),
                        high=float(existing["high"]),
                        low=float(existing["low"]),
                        close=float(existing["close"]),
                        volume=float(existing["volume"]),
                        source=existing["source"],
                        received_at_ms=int(existing["received_at_ms"]),
                    )
                if (
                    existing is not None
                    and existing_candle is not None
                    and existing_candle.market_content_sha256() != candle.market_content_sha256()
                ):
                    # Não sobrescrever silenciosamente uma vela já usada em análises.
                    # A origem é metadado; só diferenças OHLCV são conflito de mercado.
                    from .audit_storage import conflict_key

                    payload = {
                        "symbol": candle.symbol,
                        "interval": candle.interval,
                        "open_time_ms": candle.open_time_ms,
                        "stored_source": existing["source"],
                        "incoming_source": candle.source,
                        "stored_received_at_ms": existing["received_at_ms"],
                        "incoming_received_at_ms": candle.received_at_ms,
                        "stored_sha256": existing["content_sha256"],
                        "incoming_sha256": incoming_hash,
                    }
                    key = conflict_key(payload)
                    if self._conflict_audit_keys is None:
                        self._conflict_audit_keys = {
                            conflict_key(json.loads(r[0]))
                            for r in self._conn.execute(
                                "SELECT payload_json FROM audit WHERE kind='candle_content_conflict'"
                            )
                        }
                    if key not in self._conflict_audit_keys:
                        try:
                            self._conn.execute(
                                "INSERT INTO audit (ts_ms, kind, payload_json) VALUES (?,?,?)",
                                (
                                    int(time.time() * 1000),
                                    "candle_content_conflict",
                                    json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                                ),
                            )
                            self._conn.commit()
                        except sqlite3.Error:
                            self._conn.rollback()
                            raise
                        self._conflict_audit_keys.add(key)
                # Encerra a transacao aberta pela tentativa de inserir uma vela duplicada.
                self._conn.rollback()
                return False
            except Exception:
                self._conn.rollback()
                raise

    def candle_provenance(self, symbol: str, interval: str, open_time_ms: int) -> dict:
        with self._lock:
            return get_candle_provenance(
                self._conn,
                candle_table="candles",
                symbol=symbol,
                interval=interval,
                open_time_ms=open_time_ms,
            )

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

    def resolve_decision(self, decision_id: int, outcome: str, close_at_horizon: float, resolved_at_ms: int) -> None:
        with self._lock:
            row = self._conn.execute("SELECT features_json, votes_json FROM decisions WHERE id=?", (decision_id,)).fetchone()
            if row is None:
                raise SafetyError("decisão inexistente")
            before = (row["features_json"], row["votes_json"])
            self._conn.execute(
                """UPDATE decisions SET outcome=?, resolved_at_ms=?, close_at_horizon=? WHERE id=?""",
                (outcome, resolved_at_ms, close_at_horizon, decision_id),
            )
            after = self._conn.execute(
                "SELECT features_json, votes_json FROM decisions WHERE id=?", (decision_id,)
            ).fetchone()
            if (after["features_json"], after["votes_json"]) != before:
                raise SafetyError("resolução alterou dados da decisão")
            self._conn.commit()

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
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                current = self._conn.execute(
                    "SELECT id FROM paper_sessions WHERE archived_at_ms IS NULL ORDER BY id DESC LIMIT 1"
                ).fetchone()
                current_id = None if current is None else int(current["id"])
                if current_id is None:
                    pending = 0
                    for table in ("auto_trades", "paper_trades", "experimental_trades"):
                        pending += int(self._conn.execute(
                            f"SELECT COUNT(*) FROM {table} WHERE session_id IS NULL"
                        ).fetchone()[0])
                    if pending:
                        cur = self._conn.execute(
                            "INSERT INTO paper_sessions (started_at_ms, archived_at_ms, balance_start) VALUES (0, NULL, 20)"
                        )
                        current_id = int(cur.lastrowid)
                # Encerrar o AUTO antes de trocar a sessão: nenhuma operação aberta
                # pode ficar escondida na sessão arquivada nem liquidar contra o novo saldo.
                auto_open = self._conn.execute(
                    "SELECT id FROM auto_trades WHERE status='OPEN' AND result IS NULL ORDER BY id"
                ).fetchall()
                auto_canceled_count = len(auto_open)
                if auto_canceled_count:
                    auto_balance = float(self._conn.execute(
                        "SELECT balance FROM auto_account WHERE id=1"
                    ).fetchone()[0])
                    self._conn.execute(
                        """UPDATE auto_trades
                           SET status='CANCELED', result='CANCELED', pnl=0.0,
                               balance_after=?, closed_at_ms=?
                           WHERE status='OPEN' AND result IS NULL""",
                        (auto_balance, int(now_ms)),
                    )
                self._conn.execute("UPDATE auto_mode SET enabled=0 WHERE id=1")
                # Encerrar também os ledgers PAPER/experimental antes de zerar as contas.
                # Caso contrário, as operações da sessão arquivada deixam de ser visíveis
                # aos leitores que filtram pela sessão ativa e nunca mais são liquidadas.
                paper_open = self._conn.execute(
                    "SELECT id FROM paper_trades WHERE result IS NULL ORDER BY id"
                ).fetchall()
                experimental_open = self._conn.execute(
                    "SELECT id FROM experimental_trades WHERE result IS NULL ORDER BY id"
                ).fetchall()
                paper_canceled_count = len(paper_open)
                experimental_canceled_count = len(experimental_open)
                paper_balance = float(self._conn.execute(
                    "SELECT balance FROM paper_account WHERE id=1"
                ).fetchone()[0])
                experimental_balance = float(self._conn.execute(
                    "SELECT balance FROM experimental_account WHERE id=1"
                ).fetchone()[0])
                if paper_canceled_count:
                    self._conn.execute(
                        """UPDATE paper_trades
                           SET result='CANCELED', pnl=0.0, balance_after=?, closed_at_ms=?
                           WHERE result IS NULL""",
                        (paper_balance, int(now_ms)),
                    )
                if experimental_canceled_count:
                    self._conn.execute(
                        """UPDATE experimental_trades
                           SET result='CANCELED', pnl=0.0, balance_after=?, closed_at_ms=?
                           WHERE result IS NULL""",
                        (experimental_balance, int(now_ms)),
                    )
                archived_id = None
                if current_id is not None:
                    self._conn.execute(
                        "UPDATE paper_sessions SET archived_at_ms=? WHERE id=?",
                        (int(now_ms), current_id),
                    )
                    for table in ("auto_trades", "paper_trades", "experimental_trades", "auto_decisions"):
                        self._conn.execute(
                            f"UPDATE {table} SET session_id=? WHERE session_id IS NULL",
                            (current_id,),
                        )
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
                self._conn.execute(
                    "INSERT INTO audit (ts_ms, kind, payload_json) VALUES (?,?,?)",
                    (int(now_ms), "auto_cancel_on_session_reset", json.dumps({
                        "canceled_open_trades": auto_canceled_count,
                        "auto_enabled_after_reset": False,
                        "archived_session_id": archived_id,
                        "new_session_id": new_id,
                    }, ensure_ascii=False)),
                )
                self._conn.execute(
                    "INSERT INTO audit (ts_ms, kind, payload_json) VALUES (?,?,?)",
                    (int(now_ms), "paper_ledgers_cancel_on_session_reset", json.dumps({
                        "paper_canceled_open_trades": paper_canceled_count,
                        "experimental_canceled_open_trades": experimental_canceled_count,
                        "archived_session_id": archived_id,
                        "new_session_id": new_id,
                    }, ensure_ascii=False)),
                )
                self._conn.execute(
                    "INSERT INTO audit (ts_ms, kind, payload_json) VALUES (?,?,?)",
                    (int(now_ms), "paper_session", json.dumps({
                        "session_id": new_id, "archived_session_id": archived_id, "deleted": False,
                    }, ensure_ascii=False)),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        self._remember_operar(False)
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

    def add_learning_sample(self, row: dict) -> bool:
        features = row.get("features") if isinstance(row.get("features"), str) else json.dumps(row.get("features") or {}, ensure_ascii=False, default=str)
        try:
            with self._lock:
                self._conn.execute(
                    """INSERT INTO learning_samples (
                        trade_key, session_id, recorded_at_ms, symbol, expiry, method, direction, result,
                        regime, pattern, context_key, reason, features_json, entry_close, exit_close
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        row["trade_key"], row.get("session_id"), int(row["recorded_at_ms"]), row["symbol"],
                        row.get("expiry") or "1m", row.get("method") or "", row["direction"], row["result"],
                        row.get("regime"), row.get("pattern"), row.get("context_key"), row.get("reason"),
                        features, float(row["entry_close"]), float(row["exit_close"]),
                    ),
                )
                self._conn.commit()
            return True
        except sqlite3.IntegrityError:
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

    def set_paper_account_atomic(
        self, account_fields: dict, audit_kind: str, audit_payload: dict,
        expected_account: dict | None = None,
    ) -> None:
        """Atualiza a conta PAPER e sua auditoria em uma única transação."""
        self.ensure_account()
        keys = [
            "balance", "peak", "stake", "consecutive_losses", "status", "wins", "losses",
            "ties", "hypothetical_payout", "day_key", "day_pnl", "reserved", "exposure", "last_was_loss",
        ]
        audit_json = json.dumps(audit_payload, ensure_ascii=False, default=str, allow_nan=False)
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                current = self._conn.execute("SELECT * FROM paper_account WHERE id=1").fetchone()
                if expected_account is not None and (
                    current is None or any(current[key] != expected_account.get(key) for key in keys)
                ):
                    raise RuntimeError("conta PAPER mudou durante a preparação da atualização")
                sets = ", ".join(f"{key}=?" for key in keys)
                updated = self._conn.execute(
                    f"UPDATE paper_account SET {sets} WHERE id=1",
                    [account_fields.get(key) for key in keys],
                )
                if updated.rowcount != 1:
                    raise RuntimeError("conta PAPER indisponível durante atualização")
                self._conn.execute(
                    "INSERT INTO audit (ts_ms, kind, payload_json) VALUES (?,?,?)",
                    (int(time.time() * 1000), audit_kind, audit_json),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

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
        """Atualiza o espelho legado; o estado persistido em auto_mode é a fonte da verdade."""
        try:
            self._operar_flag().write_text("1" if enabled else "0", encoding="utf-8")
        except OSError:
            # A transação do banco já foi confirmada. Não retornar erro enganoso
            # ao chamador nem sugerir rollback quando apenas o espelho falhou.
            logging.getLogger(__name__).exception(
                "Falha ao atualizar o espelho operar.on; auto_mode no SQLite permanece autoritativo"
            )

    def auto_enabled(self) -> bool:
        self.ensure_auto()
        with self._lock:
            row = self._conn.execute("SELECT enabled FROM auto_mode WHERE id=1").fetchone()
        return bool(int(row["enabled"]))

    def set_auto_enabled_and_cancel(
        self, enabled: bool, *, audit_payload: dict | None = None
    ) -> list[dict]:
        """Atualiza o modo, registra auditoria e cancela operações na mesma transação."""
        self.ensure_auto()
        canceled: list[dict] = []
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    "UPDATE auto_mode SET enabled=? WHERE id=1",
                    (1 if enabled else 0,),
                )
                if not enabled:
                    rows = self._conn.execute(
                        "SELECT * FROM auto_trades WHERE status='OPEN' AND result IS NULL ORDER BY id"
                    ).fetchall()
                    canceled = [dict(row) for row in rows]
                    if canceled:
                        now_ms = int(time.time() * 1000)
                        balance_row = self._conn.execute(
                            "SELECT balance FROM auto_account WHERE id=1"
                        ).fetchone()
                        balance = float(balance_row["balance"])
                        self._conn.execute(
                            """UPDATE auto_trades
                               SET status='CANCELED', result='CANCELED', pnl=0.0,
                                   balance_after=?, closed_at_ms=?
                               WHERE status='OPEN' AND result IS NULL""",
                            (balance, now_ms),
                        )
                    payload = {
                        "canceled_count": len(canceled),
                        "canceled_ids": [int(t["id"]) for t in canceled],
                        "symbols": [t["symbol"] for t in canceled],
                        "paper_only": True,
                    }
                    self._conn.execute(
                        "INSERT INTO audit (ts_ms, kind, payload_json) VALUES (?,?,?)",
                        (int(time.time() * 1000), "auto_cancel_on_off", json.dumps(payload, ensure_ascii=False, default=str, allow_nan=False)),
                    )
                if audit_payload is not None:
                    mode_payload = dict(audit_payload)
                    mode_payload.update({
                        "canceled_open_trades": len(canceled),
                        "canceled_ids": [int(t["id"]) for t in canceled],
                        "portfolio_mode": str(self._conn.execute(
                            "SELECT portfolio_mode FROM auto_mode WHERE id=1"
                        ).fetchone()["portfolio_mode"]),
                    })
                    self._conn.execute(
                        "INSERT INTO audit (ts_ms, kind, payload_json) VALUES (?,?,?)",
                        (int(time.time() * 1000), "auto_mode", json.dumps(mode_payload, ensure_ascii=False, default=str, allow_nan=False)),
                    )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        self._remember_operar(bool(enabled))
        return canceled

    def set_auto_enabled(self, enabled: bool) -> None:
        """Compatibilidade: usa a mesma transação segura de desligamento/cancelamento."""
        self.set_auto_enabled_and_cancel(bool(enabled))

    def auto_portfolio_mode(self) -> str:
        self.ensure_auto()
        with self._lock:
            row = self._conn.execute("SELECT portfolio_mode FROM auto_mode WHERE id=1").fetchone()
        raw = str(row["portfolio_mode"] if row and row["portfolio_mode"] else "10_ATIVOS").strip().upper()
        return raw if raw in ("SNIPER", "3_ATIVOS", "10_ATIVOS") else "10_ATIVOS"

    def set_auto_portfolio_mode(
        self, mode: str, *, audit_payload: dict | None = None
    ) -> None:
        normalized = str(mode or "").strip().upper()
        if normalized not in ("SNIPER", "3_ATIVOS", "10_ATIVOS"):
            raise ValueError("portfolio_mode inválido; use 'SNIPER', '3_ATIVOS' ou '10_ATIVOS'")
        self.ensure_auto()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute("UPDATE auto_mode SET portfolio_mode=? WHERE id=1", (normalized,))
                if audit_payload is not None:
                    payload = dict(audit_payload)
                    payload["portfolio_mode"] = normalized
                    self._conn.execute(
                        "INSERT INTO audit (ts_ms, kind, payload_json) VALUES (?,?,?)",
                        (int(time.time() * 1000), "auto_portfolio_mode", json.dumps(payload, ensure_ascii=False, default=str, allow_nan=False)),
                    )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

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

    def add_auto_trade(
        self,
        trade: dict,
        *,
        max_assets_allowed: int | None = None,
        audit_payload: dict | None = None,
    ) -> int | None:
        """Insere trade histórico ou, para entrada aberta, valida todos os limites atomicamente."""
        self.ensure_auto()
        session_id = trade.get("session_id")
        raw_symbol = trade.get("symbol")
        result_value = trade.get("result")
        is_open_trade = result_value not in ("WIN", "LOSS", "EMPATE", "CANCELED")
        symbol = (
            str(raw_symbol).strip()
            if is_open_trade and isinstance(raw_symbol, str)
            else str(trade["symbol"])
        )
        if is_open_trade:
            # A camada de persistência também protege a entrada: não confiar
            # apenas na validação feita pelo scanner/chamador.
            direction = str(trade.get("direction", "")).strip().upper()
            interval = str(trade.get("interval", "")).strip().lower()
            if symbol not in ASSETS:
                raise ValueError("símbolo da operação PAPER fora da lista permitida")
            if audit_payload is not None and not isinstance(audit_payload, dict):
                raise ValueError("payload de auditoria PAPER inválido")
            if direction not in ("COMPRA", "VENDA"):
                raise ValueError("direção da operação PAPER inválida")
            if interval not in ("1m", "5m", "15m", "30m", "1h"):
                raise ValueError("timeframe da operação PAPER inválido")
            opened_at_ms = trade.get("opened_at_ms")
            horizon = trade.get("horizon")
            if (
                isinstance(opened_at_ms, bool)
                or not isinstance(opened_at_ms, Integral)
                or opened_at_ms < 0
                or opened_at_ms % 60_000 != 0
            ):
                raise ValueError("timestamp de abertura PAPER inválido ou fora do limite M1")
            if isinstance(horizon, bool) or not isinstance(horizon, Integral) or horizon <= 0:
                raise ValueError("horizonte da operação PAPER inválido")
            try:
                entry_close = float(trade.get("entry_close"))
                payout_rate = float(trade.get("payout_rate"))
                requested_stake = float(trade.get("stake"))
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError("valores numéricos da operação PAPER inválidos") from exc
            if not math.isfinite(entry_close) or entry_close <= 0:
                raise ValueError("preço de entrada PAPER inválido")
            if not math.isfinite(payout_rate) or not 0 <= payout_rate <= 1:
                raise ValueError("payout PAPER inválido")
            if not math.isfinite(requested_stake) or requested_stake <= 0:
                raise ValueError("stake PAPER inválida")
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                mode = self._conn.execute(
                    "SELECT enabled, portfolio_mode FROM auto_mode WHERE id=1"
                ).fetchone()
                if is_open_trade:
                    if mode is None or not bool(int(mode["enabled"])):
                        self._conn.rollback()
                        return None
                    account = self._conn.execute(
                        "SELECT balance FROM auto_account WHERE id=1"
                    ).fetchone()
                    stake = float(trade["stake"])
                    if account is None or not math.isfinite(stake) or stake <= 0:
                        self._conn.rollback()
                        return None
                    current_balance = float(account["balance"])
                    if not math.isfinite(current_balance) or current_balance + 1e-9 < stake:
                        self._conn.rollback()
                        return None
                    # Revalida banca e modo de carteira com os valores protegidos pelo lock.
                    bankroll_cap = min(10, int(current_balance // (stake * 5.0)))
                    portfolio_mode = str(mode["portfolio_mode"] or "10_ATIVOS").strip().upper()
                    mode_cap = 1 if portfolio_mode == "SNIPER" else (
                        3 if portfolio_mode == "3_ATIVOS" else 10
                    )
                    effective_cap = min(
                        mode_cap,
                        bankroll_cap,
                        max(0, int(max_assets_allowed)) if max_assets_allowed is not None else 10,
                    )
                else:
                    stake = float(trade["stake"])
                if session_id is None:
                    session_row = self._conn.execute(
                        """SELECT id FROM paper_sessions
                           WHERE archived_at_ms IS NULL ORDER BY id DESC LIMIT 1"""
                    ).fetchone()
                    session_id = None if session_row is None else int(session_row["id"])
                if is_open_trade:
                    if session_id is None:
                        duplicate = self._conn.execute(
                            "SELECT 1 FROM auto_trades WHERE symbol=? AND status='OPEN' AND result IS NULL LIMIT 1",
                            (symbol,),
                        ).fetchone()
                        active = self._conn.execute(
                            "SELECT COUNT(*) AS n FROM auto_trades WHERE status='OPEN' AND result IS NULL"
                        ).fetchone()
                    else:
                        duplicate = self._conn.execute(
                            """SELECT 1 FROM auto_trades
                               WHERE symbol=? AND session_id=? AND status='OPEN' AND result IS NULL LIMIT 1""",
                            (symbol, session_id),
                        ).fetchone()
                        active = self._conn.execute(
                            """SELECT COUNT(*) AS n FROM auto_trades
                               WHERE session_id=? AND status='OPEN' AND result IS NULL""",
                            (session_id,),
                        ).fetchone()
                    if duplicate is not None or int(active["n"]) >= effective_cap:
                        self._conn.rollback()
                        return None
                cur = self._conn.execute(
                    """INSERT INTO auto_trades (
                        symbol, direction, stake, label, certified, payout_source, payout_rate, payout_label,
                        result, pnl, balance_after, opened_at_ms, closed_at_ms, horizon, entry_close, interval, signal_source, session_id, status
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        symbol, direction if is_open_trade else trade["direction"], stake, trade["label"],
                        1 if trade.get("certified") else 0, trade["payout_source"], trade.get("payout_rate"),
                        trade["payout_label"], result_value, trade.get("pnl"), trade.get("balance_after"),
                        trade["opened_at_ms"], trade.get("closed_at_ms"), trade["horizon"], trade["entry_close"],
                        interval if is_open_trade else trade["interval"], trade["signal_source"], session_id,
                        "SETTLED" if result_value in ("WIN", "LOSS", "EMPATE") else ("CANCELED" if result_value == "CANCELED" else "OPEN"),
                    ),
                )
                if is_open_trade:
                    self._conn.execute(
                        "UPDATE auto_account SET stake=? WHERE id=1", (stake,)
                    )
                if is_open_trade and audit_payload is not None:
                    payload = dict(audit_payload)
                    payload["trade_id"] = int(cur.lastrowid)
                    self._conn.execute(
                        "INSERT INTO audit (ts_ms, kind, payload_json) VALUES (?,?,?)",
                        (
                            int(time.time() * 1000),
                            "auto_open",
                            json.dumps(payload, ensure_ascii=False, default=str, allow_nan=False),
                        ),
                    )
                self._conn.commit()
                return int(cur.lastrowid)
            except Exception:
                self._conn.rollback()
                raise

    def open_auto_trades(self) -> list[dict]:
        self.ensure_auto()
        session_id = self.current_session_id()
        with self._lock:
            if session_id is None:
                rows = self._conn.execute("SELECT * FROM auto_trades WHERE status='OPEN' AND result IS NULL ORDER BY id").fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM auto_trades WHERE status='OPEN' AND result IS NULL AND session_id=? ORDER BY id",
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
        """Marca operações abertas como canceladas sem apagar seu histórico."""
        self.ensure_auto()
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM auto_trades WHERE status='OPEN' AND result IS NULL ORDER BY id"
            ).fetchall()
            canceled = [dict(row) for row in rows]
            if canceled:
                now_ms = int(time.time() * 1000)
                balance = float(self._conn.execute("SELECT balance FROM auto_account WHERE id=1").fetchone()[0])
                self._conn.execute(
                    """UPDATE auto_trades
                       SET status='CANCELED', result='CANCELED', pnl=0.0,
                           balance_after=?, closed_at_ms=?
                       WHERE status='OPEN' AND result IS NULL""",
                    (balance, now_ms),
                )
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
        """Compatibilidade para replay histórico; não liquida operações automáticas ativas."""
        with self._lock:
            self._conn.execute(
                """UPDATE auto_trades
                   SET status='SETTLED', result=?, pnl=?, balance_after=?, closed_at_ms=?, exit_close=?
                   WHERE id=? AND (status='OPEN' OR (status='SETTLED' AND exit_close IS NULL))""",
                (result, pnl, balance_after, int(closed_at_ms), exit_close, int(trade_id)),
            )
            self._conn.commit()

    def settle_auto_trade_atomic(
        self,
        trade_id: int,
        *,
        exit_close: float,
        closed_at_ms: int,
        fixed_stake: float,
        payout_rate: float,
        audit_payload: dict,
    ) -> dict | None:
        """Liquida trade, atualiza banca e grava auditoria numa única transação.

        A condição status='OPEN' e result IS NULL torna a operação idempotente:
        uma segunda chamada para o mesmo trade não altera banca nem contadores.
        """
        self.ensure_auto()
        if isinstance(trade_id, bool) or not isinstance(trade_id, Integral) or trade_id <= 0:
            raise ValueError("trade_id PAPER inválido")
        if isinstance(closed_at_ms, bool) or not isinstance(closed_at_ms, Integral) or closed_at_ms < 0:
            raise ValueError("timestamp de liquidação PAPER inválido")
        try:
            exit_price_input = float(exit_close)
            stake_input = float(fixed_stake)
            payout_input = float(payout_rate)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("valores numéricos de liquidação PAPER inválidos") from exc
        if not math.isfinite(exit_price_input) or exit_price_input <= 0:
            raise ValueError("preço de saída PAPER inválido")
        if not math.isfinite(stake_input) or stake_input <= 0:
            raise ValueError("stake PAPER inválida")
        if not math.isfinite(payout_input) or not 0 <= payout_input <= 1:
            raise ValueError("payout PAPER fora do intervalo permitido")
        if not isinstance(audit_payload, dict):
            raise ValueError("payload de auditoria PAPER inválido")
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                mode = self._conn.execute("SELECT enabled FROM auto_mode WHERE id=1").fetchone()
                if mode is None or not bool(int(mode["enabled"])):
                    self._conn.rollback()
                    return None
                row = self._conn.execute(
                    "SELECT * FROM auto_trades WHERE id=? AND status='OPEN' AND result IS NULL",
                    (int(trade_id),),
                ).fetchone()
                if row is None:
                    self._conn.rollback()
                    return None
                trade = dict(row)
                interval_ms = {
                    "1m": 60_000,
                    "5m": 300_000,
                    "15m": 900_000,
                    "30m": 1_800_000,
                    "1h": 3_600_000,
                }.get(str(trade.get("interval") or "").lower())
                opened_at_ms = trade.get("opened_at_ms")
                horizon = trade.get("horizon")
                if (
                    interval_ms is None
                    or isinstance(opened_at_ms, bool)
                    or not isinstance(opened_at_ms, Integral)
                    or opened_at_ms < 0
                    or isinstance(horizon, bool)
                    or not isinstance(horizon, Integral)
                    or horizon <= 0
                    or opened_at_ms % 60_000 != 0
                    or int(closed_at_ms) != opened_at_ms + horizon * interval_ms
                ):
                    raise RuntimeError("liquidação PAPER fora do vencimento exato da operação")
                stake = stake_input
                stored_stake = float(trade["stake"])
                entry = float(trade["entry_close"])
                exit_price = exit_price_input
                if (
                    not math.isfinite(stored_stake)
                    or abs(stored_stake - stake) > 1e-6
                    or not math.isfinite(entry)
                    or entry <= 0
                    or trade["direction"] not in ("COMPRA", "VENDA")
                ):
                    raise RuntimeError("operação PAPER persistida possui dados inválidos")
                if exit_price == entry:
                    result, pnl = "EMPATE", 0.0
                else:
                    won = (trade["direction"] == "COMPRA" and exit_price > entry) or (
                        trade["direction"] == "VENDA" and exit_price < entry
                    )
                    result, pnl = ("WIN", stake * payout_input) if won else ("LOSS", -stake)
                account = self._conn.execute("SELECT * FROM auto_account WHERE id=1").fetchone()
                if account is None:
                    raise RuntimeError("conta PAPER automática inexistente")
                current_balance = float(account["balance"])
                current_peak = float(account["peak"])
                if not math.isfinite(current_balance) or not math.isfinite(current_peak):
                    raise RuntimeError("saldo ou pico da conta PAPER inválido")
                balance = current_balance + pnl
                if not math.isfinite(balance):
                    raise RuntimeError("liquidação PAPER produziria saldo não finito")
                wins = int(account["wins"]) + (1 if result == "WIN" else 0)
                losses = int(account["losses"]) + (1 if result == "LOSS" else 0)
                ties = int(account["ties"]) + (1 if result == "EMPATE" else 0)
                status = "PAUSA_CAPITAL" if balance + 1e-9 < stake else (
                    "ATIVA" if account["status"] == "PAUSA_CAPITAL" else account["status"]
                )
                cur = self._conn.execute(
                    """UPDATE auto_trades
                       SET status='SETTLED', result=?, pnl=?, balance_after=?, closed_at_ms=?, exit_close=?
                       WHERE id=? AND status='OPEN' AND result IS NULL""",
                    (result, pnl, balance, int(closed_at_ms), exit_price, int(trade_id)),
                )
                if cur.rowcount != 1:
                    self._conn.rollback()
                    return None
                self._conn.execute(
                    """UPDATE auto_account SET balance=?, peak=?, stake=?, wins=?, losses=?, ties=?, status=?
                       WHERE id=1""",
                    (balance, max(current_peak, balance), stake, wins, losses, ties, status),
                )
                payload = dict(audit_payload)
                payload.update({"trade_id": int(trade_id), "result": result, "pnl": pnl, "paper_only": True})
                self._conn.execute(
                    "INSERT INTO audit (ts_ms, kind, payload_json) VALUES (?,?,?)",
                    (int(closed_at_ms), "auto_settle", json.dumps(payload, ensure_ascii=False, default=str, allow_nan=False)),
                )
                self._conn.commit()
                return {"trade_id": int(trade_id), "result": result, "pnl": pnl, "balance": balance, "label": trade["label"]}
            except Exception:
                self._conn.rollback()
                raise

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
                "SELECT * FROM auto_trades WHERE status='SETTLED' AND result IN ('WIN','LOSS','EMPATE') ORDER BY closed_at_ms, id"
            ).fetchall()
        return [dict(row) for row in rows]

    def audit(self, kind: str, payload: dict) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO audit (ts_ms, kind, payload_json) VALUES (?,?,?)",
                (int(time.time() * 1000), kind, json.dumps(payload, ensure_ascii=False, default=str, allow_nan=False)),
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


    def open_paper_trade_atomic(
        self, trade: dict, account_fields: dict, audit_payload: dict,
        expected_account: dict | None = None,
    ) -> int:
        """Grava trade, conta e auditoria PAPER em uma única transação."""
        self.ensure_account()
        audit_json = json.dumps(audit_payload, ensure_ascii=False, default=str, allow_nan=False)
        keys = [
            "balance", "peak", "stake", "consecutive_losses", "status", "wins", "losses",
            "ties", "hypothetical_payout", "day_key", "day_pnl", "reserved", "exposure", "last_was_loss",
        ]
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                if expected_account is not None:
                    current = self._conn.execute("SELECT * FROM paper_account WHERE id=1").fetchone()
                    if current is None or any(current[key] != expected_account.get(key) for key in keys):
                        raise RuntimeError("conta PAPER mudou durante a preparação da abertura")
                decision_id = trade.get("decision_id")
                if isinstance(decision_id, bool):
                    raise ValueError("decision_id inválido (booleano)")
                if decision_id is not None:
                    dup_row = self._conn.execute(
                        "SELECT id FROM paper_trades WHERE decision_id=? LIMIT 1",
                        (int(decision_id),),
                    ).fetchone()
                    if dup_row is not None:
                        raise RuntimeError(f"operação PAPER duplicada para decision_id={int(decision_id)}")
                session_row = self._conn.execute(
                    "SELECT id FROM paper_sessions WHERE archived_at_ms IS NULL ORDER BY id DESC LIMIT 1"
                ).fetchone()
                session_id = None if session_row is None else int(session_row["id"])
                cur = self._conn.execute(
                    """INSERT INTO paper_trades (
                        decision_id, symbol, direction, stake, payout_source, payout_rate,
                        result, pnl, balance_after, opened_at_ms, closed_at_ms, horizon, entry_close, session_id
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        trade.get("decision_id"), trade["symbol"], trade["direction"], trade["stake"],
                        trade["payout_source"], trade.get("payout_rate"), trade.get("result"),
                        trade.get("pnl"), trade.get("balance_after"), trade["opened_at_ms"],
                        trade.get("closed_at_ms"), trade["horizon"], trade["entry_close"], session_id,
                    ),
                )
                sets = ", ".join(f"{key}=?" for key in keys)
                account_cur = self._conn.execute(
                    f"UPDATE paper_account SET {sets} WHERE id=1",
                    [account_fields.get(key) for key in keys],
                )
                if account_cur.rowcount != 1:
                    raise RuntimeError("conta PAPER indisponível durante abertura")
                audit_json = json.dumps(
                    {**audit_payload, "trade_id": int(cur.lastrowid)},
                    ensure_ascii=False, default=str, allow_nan=False,
                )
                self._conn.execute(
                    "INSERT INTO audit (ts_ms, kind, payload_json) VALUES (?,?,?)",
                    (int(time.time() * 1000), "paper_open", audit_json),
                )
                self._conn.commit()
                return int(cur.lastrowid)
            except Exception:
                self._conn.rollback()
                raise

    def settle_paper_trade_atomic(
        self, trade_id: int, result: str, pnl: float | None, balance_after: float,
        closed_at_ms: int, account_fields: dict, audit_payload: dict,
        expected_account: dict | None = None,
    ) -> None:
        """Liquida trade, atualiza conta e audita com rollback integral."""
        audit_json = json.dumps(audit_payload, ensure_ascii=False, default=str, allow_nan=False)
        keys = [
            "balance", "peak", "stake", "consecutive_losses", "status", "wins", "losses",
            "ties", "hypothetical_payout", "day_key", "day_pnl", "reserved", "exposure", "last_was_loss",
        ]
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                if expected_account is not None:
                    current = self._conn.execute("SELECT * FROM paper_account WHERE id=1").fetchone()
                    if current is None or any(current[key] != expected_account.get(key) for key in keys):
                        raise RuntimeError("conta PAPER mudou durante a preparação da liquidação")
                cur = self._conn.execute(
                    """UPDATE paper_trades
                       SET result=?, pnl=?, balance_after=?, closed_at_ms=?
                       WHERE id=? AND result IS NULL""",
                    (result, pnl, balance_after, closed_at_ms, int(trade_id)),
                )
                if cur.rowcount != 1:
                    raise RuntimeError("operação PAPER inexistente ou já liquidada")
                account_cur = self._conn.execute(
                    f"UPDATE paper_account SET {', '.join(f'{key}=?' for key in keys)} WHERE id=1",
                    [account_fields.get(key) for key in keys],
                )
                if account_cur.rowcount != 1:
                    raise RuntimeError("conta PAPER indisponível durante liquidação")
                self._conn.execute(
                    "INSERT INTO audit (ts_ms, kind, payload_json) VALUES (?,?,?)",
                    (int(time.time() * 1000), "paper_settle", audit_json),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def open_experimental_trade_atomic(
        self, trade: dict, account_fields: dict, audit_payload: dict,
        expected_account: dict | None = None,
    ) -> int:
        """Grava trade, conta e auditoria experimental em uma transação."""
        self.ensure_experimental()
        audit_json = json.dumps(audit_payload, ensure_ascii=False, default=str, allow_nan=False)
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                account_keys = ("balance", "stake", "wins", "losses", "ties", "status")
                current = self._conn.execute("SELECT * FROM experimental_account WHERE id=1").fetchone()
                if expected_account is not None and (
                    current is None or any(current[key] != expected_account.get(key) for key in account_keys)
                ):
                    raise RuntimeError("conta experimental mudou durante a preparação da abertura")
                session_row = self._conn.execute(
                    "SELECT id FROM paper_sessions WHERE archived_at_ms IS NULL ORDER BY id DESC LIMIT 1"
                ).fetchone()
                session_id = None if session_row is None else int(session_row["id"])
                if session_id is None:
                    duplicate = self._conn.execute(
                        "SELECT 1 FROM experimental_trades WHERE symbol=? AND result IS NULL AND session_id IS NULL LIMIT 1",
                        (trade["symbol"],),
                    ).fetchone()
                else:
                    duplicate = self._conn.execute(
                        "SELECT 1 FROM experimental_trades WHERE symbol=? AND result IS NULL AND session_id=? LIMIT 1",
                        (trade["symbol"], session_id),
                    ).fetchone()
                if duplicate is not None:
                    raise RuntimeError("já existe sugestão experimental aberta neste ativo")
                cur = self._conn.execute(
                    """INSERT INTO experimental_trades (
                        symbol, direction, stake, payout_source, payout_rate, result, pnl, balance_after,
                        opened_at_ms, closed_at_ms, horizon, entry_close, interval, session_id
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        trade["symbol"], trade["direction"], trade["stake"], trade["payout_source"],
                        trade.get("payout_rate"), trade.get("result"), trade.get("pnl"),
                        trade.get("balance_after"), trade["opened_at_ms"], trade.get("closed_at_ms"),
                        trade["horizon"], trade["entry_close"], trade["interval"], session_id,
                    ),
                )
                account_cur = self._conn.execute(
                    """UPDATE experimental_account SET balance=?, stake=?, wins=?, losses=?, ties=?, status=?
                       WHERE id=1""",
                    (
                        account_fields["balance"], account_fields["stake"], account_fields["wins"],
                        account_fields["losses"], account_fields["ties"], account_fields["status"],
                    ),
                )
                if account_cur.rowcount != 1:
                    raise RuntimeError("conta experimental indisponível durante abertura")
                audit_json = json.dumps(
                    {**audit_payload, "trade_id": int(cur.lastrowid)},
                    ensure_ascii=False, default=str, allow_nan=False,
                )
                self._conn.execute(
                    "INSERT INTO audit (ts_ms, kind, payload_json) VALUES (?,?,?)",
                    (int(time.time() * 1000), "experimental_open", audit_json),
                )
                self._conn.commit()
                return int(cur.lastrowid)
            except Exception:
                self._conn.rollback()
                raise

    def settle_experimental_trade_atomic(
        self, trade_id: int, result: str, pnl: float, balance_after: float,
        closed_at_ms: int, account_fields: dict, audit_payload: dict,
        expected_account: dict | None = None,
    ) -> None:
        """Liquida trade, atualiza conta e audita com rollback integral."""
        audit_json = json.dumps(audit_payload, ensure_ascii=False, default=str, allow_nan=False)
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                account_keys = ("balance", "stake", "wins", "losses", "ties", "status")
                current = self._conn.execute("SELECT * FROM experimental_account WHERE id=1").fetchone()
                if expected_account is not None and (
                    current is None or any(current[key] != expected_account.get(key) for key in account_keys)
                ):
                    raise RuntimeError("conta experimental mudou durante a preparação da liquidação")
                cur = self._conn.execute(
                    """UPDATE experimental_trades
                       SET result=?, pnl=?, balance_after=?, closed_at_ms=?
                       WHERE id=? AND result IS NULL""",
                    (result, pnl, balance_after, closed_at_ms, int(trade_id)),
                )
                if cur.rowcount != 1:
                    raise RuntimeError("operação experimental inexistente ou já liquidada")
                account_cur = self._conn.execute(
                    """UPDATE experimental_account SET balance=?, stake=?, wins=?, losses=?, ties=?, status=?
                       WHERE id=1""",
                    (
                        account_fields["balance"], account_fields["stake"], account_fields["wins"],
                        account_fields["losses"], account_fields["ties"], account_fields["status"],
                    ),
                )
                if account_cur.rowcount != 1:
                    raise RuntimeError("conta experimental indisponível durante liquidação")
                self._conn.execute(
                    "INSERT INTO audit (ts_ms, kind, payload_json) VALUES (?,?,?)",
                    (int(time.time() * 1000), "experimental_settle", audit_json),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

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

    def set_experimental_account_atomic(
        self, account_fields: dict, audit_kind: str, audit_payload: dict,
        expected_account: dict | None = None,
    ) -> None:
        """Atualiza a conta experimental e sua auditoria em uma única transação."""
        self.ensure_experimental()
        keys = ("balance", "stake", "wins", "losses", "ties", "status")
        audit_json = json.dumps(audit_payload, ensure_ascii=False, default=str, allow_nan=False)
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                current = self._conn.execute("SELECT * FROM experimental_account WHERE id=1").fetchone()
                if expected_account is not None and (
                    current is None or any(current[key] != expected_account.get(key) for key in keys)
                ):
                    raise RuntimeError("conta experimental mudou durante a preparação da atualização")
                updated = self._conn.execute(
                    "UPDATE experimental_account SET balance=?, stake=?, wins=?, losses=?, ties=?, status=? WHERE id=1",
                    [account_fields[key] for key in keys],
                )
                if updated.rowcount != 1:
                    raise RuntimeError("conta experimental indisponível durante atualização")
                self._conn.execute(
                    "INSERT INTO audit (ts_ms, kind, payload_json) VALUES (?,?,?)",
                    (int(time.time() * 1000), audit_kind, audit_json),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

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
        """Persiste observação somente após validar preços e métricas numéricas."""
        try:
            raw_entry_close = row["entry_close"]
            if isinstance(raw_entry_close, bool):
                raise ValueError("entry_close não pode ser booleano")
            entry_close = float(raw_entry_close)
            raw_scores = {
                "meta_label_score": row.get("meta_label_score"),
                "mtf_score": row.get("mtf_score"),
                "cert_expectancy": row.get("cert_expectancy"),
            }
            if any(isinstance(value, bool) for value in raw_scores.values()):
                raise ValueError("pontuações numéricas não podem ser booleanas")
            meta_score = None if raw_scores["meta_label_score"] is None else float(raw_scores["meta_label_score"])
            mtf_score = None if raw_scores["mtf_score"] is None else float(raw_scores["mtf_score"])
            cert_expectancy = None if raw_scores["cert_expectancy"] is None else float(raw_scores["cert_expectancy"])
            def _integer_field(name: str, *, default: int | None = None) -> int:
                raw = row.get(name, default)
                if raw is None:
                    raise ValueError(f"{name} ausente")
                if isinstance(raw, bool):
                    raise ValueError(f"{name} não pode ser booleano")
                parsed = int(raw)
                numeric = float(raw)
                if not math.isfinite(numeric) or numeric != parsed:
                    raise ValueError(f"{name} deve ser inteiro finito")
                return parsed

            decided_at_ms = _integer_field("decided_at_ms")
            bucket_ms = _integer_field("bucket_ms")
            horizon = _integer_field("horizon", default=1)
            due_at_ms = _integer_field("due_at_ms")
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise ValueError("campos numéricos da observação inválidos") from exc
        if not math.isfinite(entry_close) or entry_close <= 0:
            raise ValueError("preço de entrada da observação deve ser finito e positivo")
        for field, value in (
            ("meta_label_score", meta_score),
            ("mtf_score", mtf_score),
            ("cert_expectancy", cert_expectancy),
        ):
            if value is not None and not math.isfinite(value):
                raise ValueError(f"{field} da observação deve ser finito")
        if decided_at_ms < 0 or bucket_ms < 0 or due_at_ms < 0 or horizon <= 0:
            raise ValueError("timestamps e horizonte da observação devem ser válidos")
        with self._lock:
            cur = self._conn.execute(
                """INSERT OR IGNORE INTO filter_observations (
                    decided_at_ms, bucket_ms, symbol, timeframe, direction, stage, veto_reason,
                    meta_label_score, mtf_score, regime_state, cert_positive, cert_expectancy,
                    entry_close, horizon, due_at_ms, trade_id
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    decided_at_ms,
                    bucket_ms,
                    str(row["symbol"]),
                    str(row["timeframe"]),
                    str(row["direction"]),
                    str(row["stage"]),
                    row.get("veto_reason"),
                    meta_score,
                    mtf_score,
                    row.get("regime_state"),
                    row.get("cert_positive"),
                    cert_expectancy,
                    entry_close,
                    horizon,
                    due_at_ms,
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
    ) -> bool:
        with self._lock:
            cur = self._conn.execute(
                """UPDATE filter_observations
                   SET result=?, hypothetical_pnl=?, settled_at_ms=?, exit_close=?
                   WHERE id=? AND result IS NULL""",
                (result, float(hypothetical_pnl), int(settled_at_ms), float(exit_close), int(obs_id)),
            )
            self._conn.commit()
            return bool(cur.rowcount and cur.rowcount > 0)

    def filter_observation_count(self) -> int:
        """Retorna o total persistido, independentemente da janela de leitura."""
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS total FROM filter_observations"
            ).fetchone()
        return int(row["total"] if row else 0)

    def filter_observations_with_count(self, limit: int = 2000) -> tuple[list[dict], int]:
        """Lê a amostra recente e o total sob o mesmo lock da conexão."""
        with self._lock:
            total_row = self._conn.execute(
                "SELECT COUNT(*) AS total FROM filter_observations"
            ).fetchone()
            rows = self._conn.execute(
                "SELECT * FROM filter_observations ORDER BY decided_at_ms DESC, id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        total = int(total_row["total"] if total_row else 0)
        return [dict(row) for row in rows], total

    def filter_observations(self, limit: int = 2000) -> list[dict]:
        rows, _ = self.filter_observations_with_count(limit)
        return rows

    def backup_to(self, destination: str | Path) -> dict:
        """Cria snapshot consistente do SQLite, incluindo transações em WAL.

        O backup é escrito em arquivo temporário no mesmo diretório e só é
        publicado após passar em integrity_check. Não altera o banco ativo.
        """
        import hashlib

        target = Path(destination).expanduser().resolve()
        source = self.path.expanduser().resolve()
        if target == source:
            raise ValueError("O destino do backup não pode ser o banco ativo.")
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            with self._lock:
                backup_conn = sqlite3.connect(temporary)
                try:
                    # Snapshots podem conter candles, operações e trilhas de auditoria.
                    # Restringe leitura ao usuário do processo antes de gravar qualquer página.
                    os.chmod(temporary, 0o600)
                    self._conn.backup(backup_conn)
                    check = backup_conn.execute("PRAGMA integrity_check").fetchone()
                    integrity = check[0] if check else "no_result"
                    if integrity != "ok":
                        raise sqlite3.DatabaseError(f"Backup SQLite inválido: {integrity}")
                finally:
                    backup_conn.close()
            digest = hashlib.sha256()
            with temporary.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
            os.replace(temporary, target)
            return {
                "path": str(target),
                "size_bytes": target.stat().st_size,
                "sha256": digest.hexdigest(),
                "integrity": integrity,
            }
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
