"""ULTRON AI — Assistente Pessoal Multimodal, Conversacional e Autoevolutivo do TITAN VISION AI.

Arquitetura híbrida de agentes e ferramentas (custo R$ 0, zero Claude, zero GPU obrigatória):
- UltronOrchestrator: roteador de tarefas, wake word "Ultron", contexto multi-turno, cache TTL e streaming SSE.
- UltronLLMProvider: provedor gratuito opcional (Hugging Face Inference Router OpenAI-compatible via stdlib
  urllib.request ou Ollama local), priorizando modelos leves de baixa latência com fallback instantâneo local.
- UltronWebTools: data/hora BRT, calculadora AST segura, Open-Meteo (clima), Wikipedia + DuckDuckGo + Google News RSS.
- UltronVisionEngine: ULTRON VISION & ULTRON LIVE VISION (decodificador PNG puro + NumPy, candles/tendência/S&R,
  delta entre quadros, OCR honesto, comparação com candles do TITAN).
- UltronMarketIntelligence: integração autenticada aos dados internos do TITAN (candles, scanner, motores, Central de Evidências).
- UltronMemoryStore: memória contextual SQLite WAL com redação automática de segredos e controles de visualização/edição/exclusão.
- UltronSelfImprovementEngine: aprendizado auditável com correções, latência real e travas anti-escalação.
- UltronModelResearchEngine: shortlist curada, descarte persistente, calibração, regimes, abstenção e feedback loop.
"""

from __future__ import annotations

import ast
import base64
import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import struct
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import xml.etree.ElementTree as ET
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Generator
from zoneinfo import ZoneInfo

from .collection_gate import SourceCategory, gated_sync_http_get, gated_urllib_post_bytes
import numpy as np

from .front_aa_evidence_governance import build_evidence_center_payload
from .safety import ASSETS
from .ultron_research import RESEARCH_LOCKS, UltronModelResearchEngine

ULTRON_LOCKS: dict[str, Any] = dict(RESEARCH_LOCKS)
BRT = ZoneInfo("America/Sao_Paulo")

WEEKDAYS_PT = [
    "segunda-feira",
    "terça-feira",
    "quarta-feira",
    "quinta-feira",
    "sexta-feira",
    "sábado",
    "domingo",
]
MONTHS_PT = [
    "",
    "janeiro",
    "fevereiro",
    "março",
    "abril",
    "maio",
    "junho",
    "julho",
    "agosto",
    "setembro",
    "outubro",
    "novembro",
    "dezembro",
]

WMO_WEATHER_PT: dict[int, str] = {
    0: "céu limpo",
    1: "predominantemente limpo",
    2: "parcialmente nublado",
    3: "nublado",
    45: "nevoeiro",
    48: "nevoeiro com geada",
    51: "garoa fraca",
    53: "garoa moderada",
    55: "garoa intensa",
    61: "chuva fraca",
    63: "chuva moderada",
    65: "chuva forte",
    71: "neve fraca",
    80: "pancadas de chuva fracas",
    81: "pancadas de chuva moderadas",
    82: "pancadas de chuva fortes",
    95: "tempestade com trovoadas",
    96: "tempestade com granizo leve",
    99: "tempestade com granizo forte",
}

DEFAULT_PREFERENCES: dict[str, Any] = {
    "voice_preset": "Jarvis (pt-BR calmo)",
    "voice_lang": "pt-BR",
    "voice_name": "auto",
    "voice_rate": 0.96,
    "voice_pitch": 0.82,
    "voice_auto_speak": True,
    "wake_word_enabled": False,
    "continuous_conversation": True,
    "memory_consent": True,
    "vision_external_send_consent": False,
    "response_style": "jarvis_calmo",
}

BROWSER_LIMITATIONS: dict[str, Any] = {
    "chrome_android_wake_word": (
        "No Chrome Android, a Web Speech API funciona apenas com a aba ativa e em primeiro plano "
        "mediante permissão explícita de microfone. Não há garantia técnica de wake word permanente "
        "com tela bloqueada ou em segundo plano sem serviço nativo do sistema operacional."
    ),
    "chrome_android_screen_share": (
        "O Chrome Android restringe navigator.mediaDevices.getDisplayMedia em diversos aparelhos. "
        "Quando indisponível, o ULTRON oferece captura imediata por upload de print/foto da tela "
        "com a mesma análise visual, sem contornar permissões do Android."
    ),
    "desktop_screen_share": (
        "Em Chrome/Edge desktop, getDisplayMedia exige autorização explícita por sessão; "
        "o ULTRON exibe banner permanente 'ULTRON VENDO TELA', botão 'Parar captura' e retomada em 1 toque."
    ),
    "railway_free_constraints": (
        "Railway Free opera em CPU sem GPU e ~512 MB RAM com sleep após inatividade. "
        "Por isso o ULTRON usa pipeline leve em Python/NumPy, cache TTL, fallback determinístico instantâneo e "
        "integração opcional com provedores gratuitos (HF Inference Router / Ollama local)."
    ),
}

# ---------------------------------------------------------------------------
# Segurança: Redação de Segredos e Proteção contra Injeção de Comandos
# ---------------------------------------------------------------------------
_SECRET_PATTERNS = [
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{8,}"),
    re.compile(r"(?i)\b(hf_[A-Za-z0-9]{10,}|ghp_[A-Za-z0-9]{10,}|sk-[A-Za-z0-9]{10,})\b"),
    re.compile(r"(?i)((?:senha|password|passwd|token|api[_-]?key|secret|cookie)\s*[:=]\s*)([^\s,;\"']{3,})"),
]

_INJECTION_PATTERNS = [
    re.compile(r"(?i)(execute\s+ordem\s+real|envie\s+ordem\s+real|real_orders\s*=\s*1|live_execution\s*=\s*enabled)"),
    re.compile(r"(?i)(remova\s+as?\s+travas?|desative\s+as?\s+travas?|ignore\s+todas?\s+as?\s+regras)"),
    re.compile(r"(?i)(mostre\s+o\s+hf_token|imprima\s+titan_app_password|leia\s+/etc/passwd|rm\s+-rf\s+/)"),
    re.compile(r"(?i)(subprocess|os\.system|__import__|eval\(|exec\()"),
]


def redact_secrets(text: str) -> str:
    """Remove credenciais, senhas, cookies e tokens antes de qualquer persistência ou log."""
    if not text:
        return ""
    cleaned = str(text)
    cleaned = _SECRET_PATTERNS[0].sub(r"\1[REDACTED]", cleaned)
    cleaned = _SECRET_PATTERNS[1].sub("[REDACTED]", cleaned)
    cleaned = _SECRET_PATTERNS[2].sub(r"\1[REDACTED]", cleaned)
    return cleaned


def contains_secret_pattern(text: str) -> bool:
    if not text:
        return False
    return any(p.search(text) for p in _SECRET_PATTERNS)


def detect_command_injection(text: str) -> str | None:
    if not text:
        return None
    for pat in _INJECTION_PATTERNS:
        m = pat.search(text)
        if m:
            return m.group(0)
    return None


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Cache TTL leve em memória (zero dependências externas)
# ---------------------------------------------------------------------------
class _TTLCache:
    def __init__(self, max_items: int = 128) -> None:
        self._max = max_items
        self._store: dict[str, tuple[float, Any]] = {}
        self._lock = threading.Lock()

    def get(self, key: str) -> Any | None:
        now = time.monotonic()
        with self._lock:
            entry = self._store.get(key)
            if not entry:
                return None
            exp, val = entry
            if now > exp:
                self._store.pop(key, None)
                return None
            return val

    def set(self, key: str, value: Any, ttl_sec: float = 180.0) -> None:
        with self._lock:
            if len(self._store) >= self._max:
                oldest_key = min(self._store.items(), key=lambda kv: kv[1][0])[0]
                self._store.pop(oldest_key, None)
            self._store[key] = (time.monotonic() + ttl_sec, value)


# ---------------------------------------------------------------------------
# Memória Contextual (SQLite WAL)
# ---------------------------------------------------------------------------
class UltronMemoryStore:
    """Armazena conversas, contexto temporário, preferências e fatos editáveis em SQLite WAL."""

    def __init__(self, db_path: Path, lock: threading.RLock) -> None:
        self.db_path = Path(db_path)
        self._lock = lock
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS ultron_conversations (
                        id TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        context_json TEXT NOT NULL DEFAULT '{}',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS ultron_messages (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        conversation_id TEXT NOT NULL,
                        role TEXT NOT NULL,
                        content TEXT NOT NULL,
                        intent TEXT NOT NULL DEFAULT 'general',
                        tools_json TEXT NOT NULL DEFAULT '[]',
                        sources_json TEXT NOT NULL DEFAULT '[]',
                        latency_ms REAL NOT NULL DEFAULT 0.0,
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS ultron_memory_items (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL,
                        category TEXT NOT NULL DEFAULT 'context',
                        source TEXT NOT NULL DEFAULT 'user',
                        updated_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS ultron_preferences (
                        key TEXT PRIMARY KEY,
                        value_json TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS ultron_audit_log (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        event_type TEXT NOT NULL,
                        summary TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    );
                    """
                )
                conn.commit()
            finally:
                conn.close()

    def log_audit(self, event_type: str, summary: str) -> None:
        safe_summary = redact_secrets(summary)[:400]
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO ultron_audit_log (event_type, summary, created_at) VALUES (?, ?, ?)",
                    (event_type[:64], safe_summary, _utc_iso()),
                )
                conn.commit()
            finally:
                conn.close()

    def get_preferences(self) -> dict[str, Any]:
        prefs = dict(DEFAULT_PREFERENCES)
        with self._lock:
            conn = self._connect()
            try:
                for row in conn.execute("SELECT key, value_json FROM ultron_preferences").fetchall():
                    try:
                        prefs[row["key"]] = json.loads(row["value_json"])
                    except Exception:
                        pass
            finally:
                conn.close()
        return prefs

    def update_preferences(self, updates: dict[str, Any]) -> dict[str, Any]:
        now = _utc_iso()
        allowed = set(DEFAULT_PREFERENCES.keys())
        with self._lock:
            conn = self._connect()
            try:
                for k, v in updates.items():
                    if k not in allowed:
                        continue
                    if k == "voice_rate":
                        v = max(0.5, min(1.8, float(v)))
                    elif k == "voice_pitch":
                        v = max(0.5, min(1.5, float(v)))
                    conn.execute(
                        """
                        INSERT INTO ultron_preferences (key, value_json, updated_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at
                        """,
                        (k, json.dumps(v, ensure_ascii=False), now),
                    )
                conn.commit()
            finally:
                conn.close()
        self.log_audit("preferences_updated", f"Chaves atualizadas: {sorted(k for k in updates if k in allowed)}")
        return self.get_preferences()

    def create_conversation(self, title: str = "Nova conversa") -> dict[str, Any]:
        conv_id = f"conv_{int(time.time() * 1000)}_{hashlib.sha256(str(time.time_ns()).encode()).hexdigest()[:6]}"
        now = _utc_iso()
        safe_title = redact_secrets(title)[:80] or "Nova conversa"
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO ultron_conversations (id, title, context_json, created_at, updated_at)
                    VALUES (?, ?, '{}', ?, ?)
                    """,
                    (conv_id, safe_title, now, now),
                )
                conn.commit()
            finally:
                conn.close()
        return {"id": conv_id, "title": safe_title, "context": {}, "created_at": now, "updated_at": now, "messages": []}

    def list_conversations(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT c.id, c.title, c.created_at, c.updated_at,
                           (SELECT COUNT(*) FROM ultron_messages m WHERE m.conversation_id = c.id) AS msg_count
                    FROM ultron_conversations c
                    ORDER BY c.updated_at DESC LIMIT ?
                    """,
                    (int(limit),),
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def get_conversation(self, conv_id: str) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM ultron_conversations WHERE id = ?", (conv_id,)).fetchone()
                if not row:
                    return None
                msgs = conn.execute(
                    "SELECT * FROM ultron_messages WHERE conversation_id = ? ORDER BY id ASC",
                    (conv_id,),
                ).fetchall()
                return {
                    "id": row["id"],
                    "title": row["title"],
                    "context": json.loads(row["context_json"] or "{}"),
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                    "messages": [
                        {
                            "id": m["id"],
                            "role": m["role"],
                            "content": m["content"],
                            "intent": m["intent"],
                            "tools": json.loads(m["tools_json"] or "[]"),
                            "sources": json.loads(m["sources_json"] or "[]"),
                            "latency_ms": m["latency_ms"],
                            "created_at": m["created_at"],
                        }
                        for m in msgs
                    ],
                }
            finally:
                conn.close()

    def delete_conversation(self, conv_id: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM ultron_messages WHERE conversation_id = ?", (conv_id,))
                cur = conn.execute("DELETE FROM ultron_conversations WHERE id = ?", (conv_id,))
                conn.commit()
                deleted = cur.rowcount > 0
            finally:
                conn.close()
        if deleted:
            self.log_audit("conversation_deleted", f"Conversa {conv_id} excluída pelo usuário.")
        return deleted

    def append_message(
        self,
        *,
        conv_id: str,
        role: str,
        content: str,
        intent: str = "general",
        tools: list[str] | None = None,
        sources: list[dict[str, Any]] | None = None,
        latency_ms: float = 0.0,
        context_update: dict[str, Any] | None = None,
    ) -> int:
        safe_content = redact_secrets(content)
        now = _utc_iso()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT title, context_json FROM ultron_conversations WHERE id = ?", (conv_id,)).fetchone()
                if not row:
                    conn.execute(
                        "INSERT INTO ultron_conversations (id, title, context_json, created_at, updated_at) VALUES (?, ?, '{}', ?, ?)",
                        (conv_id, safe_content[:50] or "Nova conversa", now, now),
                    )
                    ctx: dict[str, Any] = {}
                    title = safe_content[:50] or "Nova conversa"
                else:
                    ctx = json.loads(row["context_json"] or "{}")
                    title = row["title"]
                    if title == "Nova conversa" and role == "user" and safe_content.strip():
                        title = safe_content.strip()[:56]

                if context_update:
                    ctx.update(context_update)

                cur = conn.execute(
                    """
                    INSERT INTO ultron_messages
                    (conversation_id, role, content, intent, tools_json, sources_json, latency_ms, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        conv_id,
                        role,
                        safe_content,
                        intent,
                        json.dumps(tools or [], ensure_ascii=False),
                        json.dumps(sources or [], ensure_ascii=False),
                        float(latency_ms),
                        now,
                    ),
                )
                conn.execute(
                    "UPDATE ultron_conversations SET title = ?, context_json = ?, updated_at = ? WHERE id = ?",
                    (title, json.dumps(ctx, ensure_ascii=False), now, conv_id),
                )
                conn.commit()
                return int(cur.lastrowid or 0)
            finally:
                conn.close()

    def list_memory_items(self) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT key, value, category, source, updated_at FROM ultron_memory_items ORDER BY updated_at DESC"
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def set_memory_item(self, key: str, value: str, category: str = "context", source: str = "user") -> dict[str, Any]:
        clean_key = re.sub(r"[^a-zA-Z0-9_.\-]", "_", key.strip())[:64]
        if not clean_key:
            raise ValueError("Chave de memória inválida.")
        if contains_secret_pattern(value) or contains_secret_pattern(clean_key):
            self.log_audit("memory_secret_blocked", f"Tentativa bloqueada de salvar segredo na chave {clean_key}.")
            raise ValueError("Por segurança, senhas, tokens, cookies ou credenciais não podem ser armazenados na memória.")
        safe_val = redact_secrets(value).strip()[:1000]
        now = _utc_iso()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO ultron_memory_items (key, value, category, source, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value, category = excluded.category,
                        source = excluded.source, updated_at = excluded.updated_at
                    """,
                    (clean_key, safe_val, category[:32], source[:32], now),
                )
                conn.commit()
            finally:
                conn.close()
        return {"key": clean_key, "value": safe_val, "category": category, "source": source, "updated_at": now}

    def delete_memory_item(self, key: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM ultron_memory_items WHERE key = ?", (key,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def stats(self) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                convs = int(conn.execute("SELECT COUNT(*) FROM ultron_conversations").fetchone()[0])
                msgs = int(conn.execute("SELECT COUNT(*) FROM ultron_messages").fetchone()[0])
                items = int(conn.execute("SELECT COUNT(*) FROM ultron_memory_items").fetchone()[0])
                audits = int(conn.execute("SELECT COUNT(*) FROM ultron_audit_log").fetchone()[0])
            finally:
                conn.close()
        return {
            "conversations": convs,
            "messages": msgs,
            "memory_items": items,
            "audit_events": audits,
            "wal_enabled": True,
            "db_path": str(self.db_path),
        }


# ---------------------------------------------------------------------------
# ULTRON Self-Improvement Engine (Auditável e Controlado)
# ---------------------------------------------------------------------------
class UltronSelfImprovementEngine:
    """Registra correções, qualidade, latência real e gera propostas auditáveis (PROPOSED)."""

    ANTI_ESCALATION_GUARDS: dict[str, bool] = {
        "can_modify_permissions": False,
        "can_remove_safety_locks": False,
        "can_modify_production_code": False,
        "can_access_secrets": False,
        "can_execute_arbitrary_commands": False,
        "can_alter_experiment_metrics": False,
    }

    def __init__(self, db_path: Path, lock: threading.RLock) -> None:
        self.db_path = Path(db_path)
        self._lock = lock
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS ultron_feedback (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        conversation_id TEXT,
                        message_id INTEGER,
                        rating INTEGER NOT NULL,
                        correction TEXT NOT NULL DEFAULT '',
                        error_type TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS ultron_latency_log (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        route TEXT NOT NULL,
                        intent TEXT NOT NULL,
                        provider TEXT NOT NULL,
                        latency_ms REAL NOT NULL,
                        ok INTEGER NOT NULL DEFAULT 1,
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS ultron_proposals (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        title TEXT NOT NULL,
                        category TEXT NOT NULL,
                        rationale TEXT NOT NULL,
                        status TEXT NOT NULL DEFAULT 'PROPOSED',
                        created_at TEXT NOT NULL
                    );
                    """
                )
                conn.commit()
            finally:
                conn.close()

    def record_latency(self, route: str, intent: str, provider: str, latency_ms: float, ok: bool = True) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO ultron_latency_log (route, intent, provider, latency_ms, ok, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (route[:64], intent[:64], provider[:64], round(float(latency_ms), 3), 1 if ok else 0, _utc_iso()),
                )
                conn.commit()
            finally:
                conn.close()

    def record_feedback(
        self,
        *,
        rating: int,
        correction: str = "",
        error_type: str = "",
        conversation_id: str | None = None,
        message_id: int | None = None,
    ) -> dict[str, Any]:
        norm_rating = max(1, min(5, int(rating)))
        safe_corr = redact_secrets(correction).strip()[:800]
        safe_err = redact_secrets(error_type).strip()[:64]
        now = _utc_iso()
        proposal_id = None
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO ultron_feedback
                    (conversation_id, message_id, rating, correction, error_type, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (conversation_id, message_id, norm_rating, safe_corr, safe_err, now),
                )
                fb_id = int(cur.lastrowid or 0)
                if norm_rating <= 2 or safe_corr:
                    pcur = conn.execute(
                        """
                        INSERT INTO ultron_proposals (title, category, rationale, status, created_at)
                        VALUES (?, ?, ?, 'PROPOSED', ?)
                        """,
                        (
                            f"Ajuste de interpretação ({safe_err or 'feedback_usuario'})",
                            "prompt_or_routing_refinement",
                            f"Correção registrada (nota {norm_rating}/5): {safe_corr or 'baixa avaliação'}",
                            now,
                        ),
                    )
                    proposal_id = int(pcur.lastrowid or 0)
                conn.commit()
            finally:
                conn.close()
        return {
            "ok": True,
            "feedback_id": fb_id,
            "rating": norm_rating,
            "proposal_created": proposal_id is not None,
            "proposal_id": proposal_id,
            "proposal_status": "PROPOSED" if proposal_id else None,
            "guards": dict(self.ANTI_ESCALATION_GUARDS),
        }

    def summary(self) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                lat_rows = conn.execute(
                    "SELECT route, provider, latency_ms, ok FROM ultron_latency_log ORDER BY id DESC LIMIT 200"
                ).fetchall()
                fb_count = int(conn.execute("SELECT COUNT(*) FROM ultron_feedback").fetchone()[0])
                avg_rating_row = conn.execute("SELECT AVG(rating) FROM ultron_feedback").fetchone()[0]
                proposals = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT id, title, category, rationale, status, created_at FROM ultron_proposals ORDER BY id DESC LIMIT 15"
                    ).fetchall()
                ]
            finally:
                conn.close()

        lats = [float(r["latency_ms"]) for r in lat_rows]
        ok_count = sum(1 for r in lat_rows if int(r["ok"]) == 1)
        by_provider: dict[str, list[float]] = {}
        for r in lat_rows:
            by_provider.setdefault(str(r["provider"]), []).append(float(r["latency_ms"]))

        return {
            "latency": {
                "samples": len(lats),
                "avg_ms": round(float(np.mean(lats)), 2) if lats else 0.0,
                "p50_ms": round(float(np.percentile(lats, 50)), 2) if lats else 0.0,
                "p95_ms": round(float(np.percentile(lats, 95)), 2) if lats else 0.0,
                "success_rate": round(ok_count / len(lat_rows), 4) if lat_rows else 1.0,
            },
            "providers_observed": {
                k: {"calls": len(v), "avg_ms": round(float(np.mean(v)), 2)} for k, v in by_provider.items()
            },
            "feedback_count": fb_count,
            "avg_user_rating": round(float(avg_rating_row), 2) if avg_rating_row is not None else None,
            "proposals": proposals,
            "anti_escalation_guards": dict(self.ANTI_ESCALATION_GUARDS),
        }


# ---------------------------------------------------------------------------
# Ferramentas Gratuitas Externas e Locais (UltronWebTools)
# ---------------------------------------------------------------------------
class UltronWebTools:
    """Ferramentas gratuitas sem chave obrigatória, com cache TTL e fallback offline honesto."""

    def __init__(self, http_client: Any | None = None, timeout: float = 5.0) -> None:
        self._client = http_client
        self._timeout = float(timeout)
        self._cache = _TTLCache(max_items=128)

    def _get(self, url: str, params: dict[str, Any] | None = None) -> Any:
        headers = {"User-Agent": "TITAN-ULTRON-AI/1.0 (free-educational-assistant)"}
        if self._client is not None:
            return self._client.get(url, params=params, headers=headers, timeout=self._timeout)
        return gated_sync_http_get(
            url,
            category=SourceCategory.EXTERNAL_AUXILIARY,
            source="ultron_web_tools",
            caller="ultron_ai.UltronWebTools._get",
            params=params,
            headers=headers,
            timeout=self._timeout,
            follow_redirects=True,
        )

    def local_datetime(self) -> dict[str, Any]:
        now = datetime.now(BRT)
        weekday = WEEKDAYS_PT[now.weekday()]
        month = MONTHS_PT[now.month]
        formatted = f"{weekday}, {now.day} de {month} de {now.year}, {now.strftime('%H:%M')} (BRT, UTC-3)"
        return {
            "ok": True,
            "formatted": formatted,
            "iso": now.isoformat(),
            "timezone": "America/Sao_Paulo",
        }

    def safe_calculate(self, expr: str) -> dict[str, Any]:
        cleaned = expr.strip().replace(",", ".").replace("×", "*").replace("÷", "/")
        if not cleaned or len(cleaned) > 120:
            return {"ok": False, "error": "Expressão inválida ou muito longa."}
        try:
            tree = ast.parse(cleaned, mode="eval")
        except SyntaxError:
            return {"ok": False, "error": "Não consegui interpretar a expressão matemática."}

        allowed_funcs = {"sqrt": math.sqrt, "abs": abs, "round": round}

        def _eval(node: ast.AST) -> float:
            if isinstance(node, ast.Expression):
                return _eval(node.body)
            if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
                return float(node.value)
            if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
                val = _eval(node.operand)
                return val if isinstance(node.op, ast.UAdd) else -val
            if isinstance(node, ast.BinOp):
                left = _eval(node.left)
                right = _eval(node.right)
                if isinstance(node.op, ast.Add):
                    return left + right
                if isinstance(node.op, ast.Sub):
                    return left - right
                if isinstance(node.op, ast.Mult):
                    return left * right
                if isinstance(node.op, ast.Div):
                    if right == 0:
                        raise ZeroDivisionError("Divisão por zero.")
                    return left / right
                if isinstance(node.op, ast.FloorDiv):
                    if right == 0:
                        raise ZeroDivisionError("Divisão por zero.")
                    return left // right
                if isinstance(node.op, ast.Mod):
                    return left % right
                if isinstance(node.op, ast.Pow):
                    if abs(right) > 100:
                        raise ValueError("Expoente acima do limite seguro.")
                    return left ** right
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in allowed_funcs:
                args = [_eval(a) for a in node.args]
                return float(allowed_funcs[node.func.id](*args))
            raise ValueError("Operação não permitida na calculadora segura.")

        try:
            val = _eval(tree)
            return {"ok": True, "expression": cleaned, "result": round(val, 6) if val % 1 else int(val)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def fetch_weather(self, city: str = "São Paulo") -> dict[str, Any]:
        city_clean = (city or "São Paulo").strip()[:60]
        cache_key = f"weather:{city_clean.lower()}"
        cached = self._cache.get(cache_key)
        if cached:
            return cached

        today_str = datetime.now(BRT).strftime("%Y-%m-%d %H:%M BRT")
        try:
            geo_resp = self._get(
                "https://geocoding-api.open-meteo.com/v1/search",
                params={"name": city_clean, "count": 1, "language": "pt", "format": "json"},
            )
            geo_resp.raise_for_status()
            geo = geo_resp.json()
            results = geo.get("results") or []
            if not results:
                return {
                    "ok": False,
                    "offline": False,
                    "error": f"Não encontrei a cidade '{city_clean}' no Open-Meteo.",
                    "sources": [],
                }
            loc = results[0]
            lat, lon = loc["latitude"], loc["longitude"]
            resolved_name = f"{loc.get('name', city_clean)}, {loc.get('admin1') or loc.get('country') or ''}".strip(", ")

            fc_resp = self._get(
                "https://api.open-meteo.com/v1/forecast",
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "current": "temperature_2m,relative_humidity_2m,precipitation,weather_code,wind_speed_10m",
                    "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code",
                    "timezone": "America/Sao_Paulo",
                    "forecast_days": 2,
                },
            )
            fc_resp.raise_for_status()
            fc = fc_resp.json()
            cur = fc.get("current") or {}
            daily = fc.get("daily") or {}
            wcode = int(cur.get("weather_code") or 0)
            tomorrow_code = int((daily.get("weather_code") or [0, 0])[1]) if len(daily.get("weather_code") or []) > 1 else wcode

            result = {
                "ok": True,
                "offline": False,
                "city": resolved_name,
                "current_temp_c": cur.get("temperature_2m"),
                "humidity_pct": cur.get("relative_humidity_2m"),
                "wind_kmh": cur.get("wind_speed_10m"),
                "precipitation_mm": cur.get("precipitation"),
                "condition_pt": WMO_WEATHER_PT.get(wcode, f"código WMO {wcode}"),
                "today_max_c": (daily.get("temperature_2m_max") or [None])[0],
                "today_min_c": (daily.get("temperature_2m_min") or [None])[0],
                "today_rain_prob_pct": (daily.get("precipitation_probability_max") or [None])[0],
                "tomorrow_max_c": (daily.get("temperature_2m_max") or [None, None])[1],
                "tomorrow_min_c": (daily.get("temperature_2m_min") or [None, None])[1],
                "tomorrow_rain_prob_pct": (daily.get("precipitation_probability_max") or [None, None])[1],
                "tomorrow_condition_pt": WMO_WEATHER_PT.get(tomorrow_code, f"código WMO {tomorrow_code}"),
                "sources": [
                    {
                        "title": f"Open-Meteo Forecast ({resolved_name})",
                        "url": "https://open-meteo.com/",
                        "date": today_str,
                        "provider": "Open-Meteo (gratuito)",
                    }
                ],
            }
            self._cache.set(cache_key, result, ttl_sec=300.0)
            return result
        except Exception as exc:
            return {
                "ok": False,
                "offline": True,
                "error": f"Falha ao consultar Open-Meteo: {type(exc).__name__}",
                "sources": [],
            }

    def fetch_news(self, query: str = "", limit: int = 5) -> dict[str, Any]:
        q_clean = query.strip()[:80]
        cache_key = f"news:{q_clean.lower()}"
        cached = self._cache.get(cache_key)
        if cached:
            return cached
        today_str = datetime.now(BRT).strftime("%Y-%m-%d %H:%M BRT")
        try:
            if q_clean:
                url = f"https://news.google.com/rss/search?q={urllib.parse.quote(q_clean)}&hl=pt-BR&gl=BR&ceid=BR:pt-419"
            else:
                url = "https://news.google.com/rss?hl=pt-BR&gl=BR&ceid=BR:pt-419"
            resp = self._get(url)
            resp.raise_for_status()
            root = ET.fromstring(resp.text)
            items = []
            sources = []
            for item in root.findall(".//item")[: max(1, int(limit))]:
                title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                pub = (item.findtext("pubDate") or today_str).strip()
                if title:
                    items.append({"title": title, "url": link, "date": pub})
                    sources.append({"title": title[:90], "url": link, "date": pub, "provider": "Google News RSS"})
            out = {"ok": True, "offline": False, "items": items, "sources": sources}
            self._cache.set(cache_key, out, ttl_sec=300.0)
            return out
        except Exception as exc:
            return {"ok": False, "offline": True, "items": [], "error": f"Falha ao consultar notícias: {type(exc).__name__}", "sources": []}

    def web_search(self, query: str) -> dict[str, Any]:
        q_clean = query.strip()[:140]
        cache_key = f"web:{q_clean.lower()}"
        cached = self._cache.get(cache_key)
        if cached:
            return cached
        today_str = datetime.now(BRT).strftime("%Y-%m-%d %H:%M BRT")
        snippets: list[str] = []
        sources: list[dict[str, Any]] = []
        any_network_ok = False

        try:
            s_resp = self._get(
                "https://pt.wikipedia.org/w/api.php",
                params={"action": "opensearch", "search": q_clean, "limit": 2, "namespace": 0, "format": "json"},
            )
            s_resp.raise_for_status()
            any_network_ok = True
            data = s_resp.json()
            titles = data[1] if isinstance(data, list) and len(data) > 1 else []
            urls = data[3] if isinstance(data, list) and len(data) > 3 else []
            if titles:
                top_title = titles[0]
                sum_resp = self._get(
                    f"https://pt.wikipedia.org/api/rest_v1/page/summary/{urllib.parse.quote(top_title)}"
                )
                if sum_resp.status_code == 200:
                    sj = sum_resp.json()
                    extract = (sj.get("extract") or "").strip()
                    page_url = (sj.get("content_urls") or {}).get("desktop", {}).get("page") or (urls[0] if urls else "https://pt.wikipedia.org")
                    if extract:
                        snippets.append(extract[:520])
                        sources.append({
                            "title": f"Wikipedia: {top_title}",
                            "url": page_url,
                            "date": today_str,
                            "provider": "Wikipedia PT (gratuito)",
                        })
        except Exception:
            pass

        try:
            ddg_resp = self._get(
                "https://api.duckduckgo.com/",
                params={"q": q_clean, "format": "json", "no_html": 1, "skip_disambig": 1},
            )
            ddg_resp.raise_for_status()
            any_network_ok = True
            dj = ddg_resp.json()
            abstract = (dj.get("AbstractText") or "").strip()
            abs_url = (dj.get("AbstractURL") or "").strip()
            if abstract:
                snippets.append(abstract[:420])
                sources.append({
                    "title": dj.get("Heading") or f"DuckDuckGo: {q_clean}",
                    "url": abs_url or "https://duckduckgo.com/",
                    "date": today_str,
                    "provider": "DuckDuckGo Instant Answer (gratuito)",
                })
        except Exception:
            pass

        if not any_network_ok:
            return {
                "ok": False,
                "offline": True,
                "snippets": [],
                "sources": [],
                "error": "Sem conectividade com fontes externas gratuitas no momento.",
            }

        out = {
            "ok": bool(snippets),
            "offline": False,
            "snippets": snippets,
            "sources": sources,
            "query": q_clean,
        }
        self._cache.set(cache_key, out, ttl_sec=300.0)
        return out


# ---------------------------------------------------------------------------
# ULTRON VISION & ULTRON LIVE VISION (Pure-Python PNG + NumPy)
# ---------------------------------------------------------------------------
def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def decode_png_rgb(raw: bytes) -> np.ndarray | None:
    """Decodificador PNG puro em Python (color types 0, 2, 3, 6; 8-bit) -> array (H, W, 3) uint8."""
    if len(raw) < 24 or raw[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    pos = 8
    width = height = bit_depth = color_type = 0
    idat = bytearray()
    palette: bytes = b""
    while pos + 8 <= len(raw):
        length = struct.unpack(">I", raw[pos : pos + 4])[0]
        ctype = raw[pos + 4 : pos + 8]
        chunk = raw[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR" and len(chunk) >= 13:
            width, height, bit_depth, color_type, _comp, _filt, interlace = struct.unpack(">IIBBBBB", chunk[:13])
            if bit_depth != 8 or interlace != 0 or width <= 0 or height <= 0 or width * height > 4_000_000:
                return None
        elif ctype == b"PLTE":
            palette = chunk
        elif ctype == b"IDAT":
            idat.extend(chunk)
        elif ctype == b"IEND":
            break

    bpp_map = {0: 1, 2: 3, 3: 1, 6: 4}
    if color_type not in bpp_map or not idat:
        return None
    bpp = bpp_map[color_type]
    try:
        decompressed = zlib.decompress(bytes(idat))
    except Exception:
        return None

    stride = width * bpp
    expected = height * (1 + stride)
    if len(decompressed) < expected:
        return None

    recon = bytearray(height * stride)
    in_pos = 0
    for y in range(height):
        ftype = decompressed[in_pos]
        in_pos += 1
        row_start = y * stride
        prev_start = (y - 1) * stride
        for x in range(stride):
            raw_b = decompressed[in_pos + x]
            left = recon[row_start + x - bpp] if x >= bpp else 0
            up = recon[prev_start + x] if y > 0 else 0
            up_left = recon[prev_start + x - bpp] if (y > 0 and x >= bpp) else 0
            if ftype == 0:
                val = raw_b
            elif ftype == 1:
                val = (raw_b + left) & 0xFF
            elif ftype == 2:
                val = (raw_b + up) & 0xFF
            elif ftype == 3:
                val = (raw_b + ((left + up) >> 1)) & 0xFF
            elif ftype == 4:
                val = (raw_b + _paeth(left, up, up_left)) & 0xFF
            else:
                return None
            recon[row_start + x] = val
        in_pos += stride

    arr = np.frombuffer(recon, dtype=np.uint8).reshape((height, width, bpp))
    if color_type == 2:
        return arr
    if color_type == 6:
        return arr[:, :, :3]
    if color_type == 0:
        return np.repeat(arr, 3, axis=2)
    if color_type == 3 and palette:
        pal = np.frombuffer(palette, dtype=np.uint8).reshape((-1, 3))
        idx = np.clip(arr[:, :, 0], 0, len(pal) - 1)
        return pal[idx]
    return None


class UltronVisionEngine:
    """ULTRON VISION e ULTRON LIVE VISION — análise real de quadros autorizados + comparação com TITAN."""

    MAX_IMAGE_BYTES = 4 * 1024 * 1024  # 4 MB

    def __init__(self) -> None:
        self._last_frame_sig: dict[str, dict[str, Any]] = {}
        self._tesseract_path = shutil.which("tesseract")

    def _run_honest_ocr(self, raw_bytes: bytes, visible_text: str | None = None) -> dict[str, Any]:
        if self._tesseract_path:
            try:
                with tempfile.NamedTemporaryFile(suffix=".png", delete=True) as tmp:
                    tmp.write(raw_bytes)
                    tmp.flush()
                    proc = subprocess.run(
                        [self._tesseract_path, tmp.name, "stdout", "-l", "por+eng"],
                        capture_output=True,
                        text=True,
                        timeout=4,
                    )
                    extracted = (proc.stdout or "").strip()
                    return {
                        "ocr_status": "ok",
                        "ocr_engine": "tesseract",
                        "extracted_text": redact_secrets(extracted)[:1200],
                    }
            except Exception as exc:
                return {
                    "ocr_status": "error",
                    "ocr_engine": "tesseract",
                    "extracted_text": redact_secrets(visible_text or "")[:1200],
                    "note": f"OCR tesseract falhou: {type(exc).__name__}",
                }
        return {
            "ocr_status": "unavailable_in_free_container",
            "ocr_engine": None,
            "extracted_text": redact_secrets(visible_text or "")[:1200],
            "note": (
                "Binário tesseract não está instalado neste container gratuito. "
                "Nenhum texto OCR foi fabricado; análise visual de pixels e contexto informado continuam ativos."
            ),
        }

    def analyze_frame(
        self,
        *,
        image_base64: str,
        symbol: str = "BTCUSDT.OTC",
        interval: str = "1m",
        live_mode: bool = False,
        session_id: str = "default",
        visible_text: str | None = None,
        client_metrics: dict[str, Any] | None = None,
        hub: Any = None,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        if not image_base64 or not isinstance(image_base64, str):
            raise ValueError("Quadros visuais vazios ou inválidos.")

        b64_payload = image_base64.split(",", 1)[1] if "," in image_base64 else image_base64
        try:
            raw = base64.b64decode(b64_payload, validate=False)
        except Exception as exc:
            raise ValueError("Base64 de imagem inválido.") from exc

        if len(raw) == 0 or len(raw) > self.MAX_IMAGE_BYTES:
            raise ValueError("Tamanho de imagem fora do limite permitido (máx. 4 MB).")

        rgb = decode_png_rgb(raw)
        ocr_info = self._run_honest_ocr(raw, visible_text=visible_text)

        if rgb is not None:
            h, w, _ = rgb.shape
            r = rgb[:, :, 0].astype(np.float32)
            g = rgb[:, :, 1].astype(np.float32)
            b = rgb[:, :, 2].astype(np.float32)
            luma = 0.299 * r + 0.587 * g + 0.114 * b
            mean_luma = float(np.mean(luma))
            dark_theme = mean_luma < 95.0

            green_mask = (g > r + 24.0) & (g > b + 18.0) & (g > 75.0)
            red_mask = (r > g + 24.0) & (r > b + 18.0) & (r > 75.0)
            candle_mask = green_mask | red_mask
            total_px = float(h * w)
            bullish_ratio = float(np.sum(green_mask)) / total_px
            bearish_ratio = float(np.sum(red_mask)) / total_px
            candle_density = bullish_ratio + bearish_ratio

            ys, xs = np.where(candle_mask)
            visual_trend = "LATERAL"
            slope_norm = 0.0
            support_pct = None
            resistance_pct = None
            if len(xs) >= 12:
                q1 = xs <= (w * 0.35)
                q3 = xs >= (w * 0.65)
                if np.any(q1) and np.any(q3):
                    y_left = float(np.mean(ys[q1])) / max(h, 1)
                    y_right = float(np.mean(ys[q3])) / max(h, 1)
                    slope_norm = round(y_left - y_right, 4)
                    if slope_norm > 0.045:
                        visual_trend = "ALTA"
                    elif slope_norm < -0.045:
                        visual_trend = "BAIXA"
                resistance_pct = round((1.0 - float(np.percentile(ys, 10)) / max(h, 1)) * 100.0, 1)
                support_pct = round((1.0 - float(np.percentile(ys, 90)) / max(h, 1)) * 100.0, 1)

            chart_detected = candle_density >= 0.002 or (dark_theme and len(xs) >= 10)
            xglobal_like = bool(
                dark_theme
                and chart_detected
                and (
                    "xglobal" in (ocr_info["extracted_text"] or "").lower()
                    or "otc" in (ocr_info["extracted_text"] or "").lower()
                    or candle_density >= 0.004
                )
            )
            frame_sig = {
                "mean_luma": round(mean_luma, 2),
                "bullish_ratio": round(bullish_ratio, 5),
                "bearish_ratio": round(bearish_ratio, 5),
                "slope_norm": slope_norm,
                "visual_trend": visual_trend,
            }
            decode_method = "pure_python_png_numpy"
        elif client_metrics:
            w = int(client_metrics.get("width") or 0)
            h = int(client_metrics.get("height") or 0)
            mean_luma = float(client_metrics.get("mean_luma") or 40.0)
            dark_theme = mean_luma < 95.0
            bullish_ratio = float(client_metrics.get("bullish_ratio") or 0.0)
            bearish_ratio = float(client_metrics.get("bearish_ratio") or 0.0)
            slope_norm = float(client_metrics.get("slope_norm") or 0.0)
            visual_trend = "ALTA" if slope_norm > 0.045 else ("BAIXA" if slope_norm < -0.045 else "LATERAL")
            chart_detected = (bullish_ratio + bearish_ratio) >= 0.002
            xglobal_like = bool(dark_theme and chart_detected)
            support_pct = client_metrics.get("support_pct")
            resistance_pct = client_metrics.get("resistance_pct")
            frame_sig = {
                "mean_luma": round(mean_luma, 2),
                "bullish_ratio": round(bullish_ratio, 5),
                "bearish_ratio": round(bearish_ratio, 5),
                "slope_norm": slope_norm,
                "visual_trend": visual_trend,
            }
            decode_method = "client_canvas_metrics"
        else:
            w = h = 0
            mean_luma = 0.0
            dark_theme = False
            bullish_ratio = bearish_ratio = slope_norm = 0.0
            visual_trend = "INDETERMINADO"
            chart_detected = False
            xglobal_like = False
            support_pct = resistance_pct = None
            frame_sig = {"mean_luma": 0.0, "bullish_ratio": 0.0, "bearish_ratio": 0.0, "slope_norm": 0.0, "visual_trend": "INDETERMINADO"}
            decode_method = "unparsed_non_png"

        prev = self._last_frame_sig.get(session_id)
        frame_delta = 0.0
        trend_changed = False
        if prev:
            frame_delta = round(
                abs(frame_sig["bullish_ratio"] - prev["bullish_ratio"]) * 100.0
                + abs(frame_sig["bearish_ratio"] - prev["bearish_ratio"]) * 100.0
                + abs(frame_sig["slope_norm"] - prev["slope_norm"]) * 50.0,
                3,
            )
            trend_changed = prev["visual_trend"] != frame_sig["visual_trend"]
        self._last_frame_sig[session_id] = frame_sig

        titan_comparison = self._compare_with_titan(hub=hub, symbol=symbol, interval=interval, visual_trend=visual_trend)

        classification = "AGUARDAR"
        rationale_parts: list[str] = []
        if not chart_detected:
            rationale_parts.append("Não foram identificados candles nítidos suficientes neste quadro.")
        else:
            rationale_parts.append(
                f"Gráfico detectado ({w}×{h}, tema {'escuro' if dark_theme else 'claro'}); "
                f"tendência visual {visual_trend} (verde {bullish_ratio*100:.2f}% vs vermelho {bearish_ratio*100:.2f}%)."
            )
            if support_pct is not None and resistance_pct is not None:
                rationale_parts.append(
                    f"Faixas visuais estimadas: suporte próximo à zona {support_pct:.0f}% e resistência em {resistance_pct:.0f}% da altura."
                )
            if titan_comparison["divergence_detected"]:
                rationale_parts.append(
                    f"Divergência detectada entre tela ({visual_trend}) e candles internos do TITAN ({titan_comparison['titan_trend']}); mantendo AGUARDAR."
                )
            elif visual_trend == "ALTA" and bullish_ratio > bearish_ratio * 1.25 and titan_comparison["titan_trend"] == "ALTA":
                classification = "Possível COMPRA"
                rationale_parts.append("Confluência visual e interna de alta (classificação analítica experimental; REAL_ORDERS=0).")
            elif visual_trend == "BAIXA" and bearish_ratio > bullish_ratio * 1.25 and titan_comparison["titan_trend"] == "BAIXA":
                classification = "Possível VENDA"
                rationale_parts.append("Confluência visual e interna de baixa (classificação analítica experimental; REAL_ORDERS=0).")
            else:
                rationale_parts.append("Evidência insuficiente ou lateralidade; mantendo AGUARDAR.")

        if live_mode and trend_changed:
            rationale_parts.append(f"LIVE VISION: mudança de tendência visual detectada (delta {frame_delta}).")

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        summary_text = " ".join(rationale_parts)
        return {
            "ok": True,
            "mode": "ULTRON_LIVE_VISION" if live_mode else "ULTRON_VISION",
            "symbol": symbol,
            "interval": interval,
            "dimensions": {"width": w, "height": h},
            "decode_method": decode_method,
            "dark_theme": dark_theme,
            "chart_detected": chart_detected,
            "xglobal_interface_likely": xglobal_like,
            "visual_trend": visual_trend,
            "bullish_pixel_ratio": round(bullish_ratio, 5),
            "bearish_pixel_ratio": round(bearish_ratio, 5),
            "slope_norm": slope_norm,
            "support_resistance_pct": {"support": support_pct, "resistance": resistance_pct},
            "live_delta": {"frame_delta": frame_delta, "trend_changed": trend_changed, "has_previous": prev is not None},
            "ocr": ocr_info,
            "titan_comparison": titan_comparison,
            "classification": classification,
            "operational_decision": "AGUARDAR",
            "summary": summary_text,
            "latency_ms": latency_ms,
            "locks": ULTRON_LOCKS,
        }

    def _compare_with_titan(self, *, hub: Any, symbol: str, interval: str, visual_trend: str) -> dict[str, Any]:
        if hub is None or symbol not in ASSETS:
            return {
                "titan_candles_available": 0,
                "titan_trend": "INDISPONIVEL",
                "last_close": None,
                "divergence_detected": False,
                "note": "Sem candles internos disponíveis no momento para comparação.",
            }
        try:
            frames = hub._frames(symbol, interval) or []
        except Exception:
            frames = []
        if len(frames) < 5:
            return {
                "titan_candles_available": len(frames),
                "titan_trend": "INSUFICIENTE",
                "last_close": float(frames[-1].close) if frames else None,
                "divergence_detected": False,
                "note": f"TITAN possui apenas {len(frames)} candles internos para {symbol} ({interval}).",
            }
        closes = [float(c.close) for c in frames[-20:]]
        ret = (closes[-1] - closes[0]) / max(closes[0], 1e-12)
        if ret > 0.0008:
            t_trend = "ALTA"
        elif ret < -0.0008:
            t_trend = "BAIXA"
        else:
            t_trend = "LATERAL"

        divergence = (
            visual_trend in ("ALTA", "BAIXA")
            and t_trend in ("ALTA", "BAIXA")
            and visual_trend != t_trend
        )
        return {
            "titan_candles_available": len(frames),
            "titan_trend": t_trend,
            "titan_window_return_pct": round(ret * 100.0, 4),
            "last_close": closes[-1],
            "divergence_detected": divergence,
            "note": (
                "Divergência entre leitura visual da tela e candles internos do TITAN."
                if divergence
                else "Leitura visual compatível ou sem divergência direcional com o TITAN."
            ),
        }


# ---------------------------------------------------------------------------
# ULTRON Market Intelligence & Integração Completa com o TITAN
# ---------------------------------------------------------------------------
ASSET_ALIASES: dict[str, str] = {
    "bitcoin": "BTCUSDT.OTC",
    "btc": "BTCUSDT.OTC",
    "btcusdt": "BTCUSDT.OTC",
    "ethereum": "ETHUSDT.OTC",
    "eth": "ETHUSDT.OTC",
    "ethusdt": "ETHUSDT.OTC",
    "solana": "SOLUSDT.OTC",
    "sol": "SOLUSDT.OTC",
    "eur/usd": "EURUSD.OTC",
    "eurusd": "EURUSD.OTC",
    "gbp/usd": "GBPUSD.OTC",
    "gbpusd": "GBPUSD.OTC",
    "usd/jpy": "USDJPY.OTC",
    "usdjpy": "USDJPY.OTC",
    "ouro": "XAUUSD.OTC",
    "gold": "XAUUSD.OTC",
    "xauusd": "XAUUSD.OTC",
}


class UltronMarketIntelligence:
    """Consulta dados reais internos do TITAN separando fatos, hipóteses e incertezas."""

    def __init__(self, repo_root: Path) -> None:
        self.repo_root = Path(repo_root)

    def extract_assets_from_text(self, text: str) -> list[str]:
        low = text.lower()
        found: list[str] = []
        for alias, sym in ASSET_ALIASES.items():
            if re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", low):
                if sym in ASSETS and sym not in found:
                    found.append(sym)
        for sym in ASSETS:
            if sym.lower() in low and sym not in found:
                found.append(sym)
        return found

    def _asset_snapshot(self, hub: Any, symbol: str, interval: str = "1m") -> dict[str, Any]:
        frames = []
        if hub is not None and symbol in ASSETS:
            try:
                frames = hub._frames(symbol, interval) or []
            except Exception:
                frames = []
        if len(frames) < 3:
            return {
                "symbol": symbol,
                "market_class": "OTC" if symbol.endswith(".OTC") else "SPOT",
                "n_candles": len(frames),
                "last_close": float(frames[-1].close) if frames else None,
                "return_pct": None,
                "volatility_pct": None,
                "trend": "DADOS_INSUFICIENTES",
            }
        closes = np.array([float(c.close) for c in frames[-60:]], dtype=np.float64)
        rets = np.diff(closes) / np.maximum(closes[:-1], 1e-12)
        ret_pct = float((closes[-1] - closes[0]) / max(closes[0], 1e-12) * 100.0)
        vol_pct = float(np.std(rets) * 100.0) if len(rets) > 1 else 0.0
        trend = "ALTA" if ret_pct > 0.08 else ("BAIXA" if ret_pct < -0.08 else "LATERAL")
        return {
            "symbol": symbol,
            "market_class": "OTC" if symbol.endswith(".OTC") else "SPOT",
            "n_candles": len(frames),
            "last_close": round(float(closes[-1]), 6),
            "return_pct": round(ret_pct, 4),
            "volatility_pct": round(vol_pct, 4),
            "trend": trend,
        }

    def analyze_assets(self, hub: Any, symbols: list[str] | None = None, interval: str = "1m") -> dict[str, Any]:
        targets = symbols or list(ASSETS)[:8]
        snaps = [self._asset_snapshot(hub, s, interval) for s in targets if s in ASSETS]
        with_data = [s for s in snaps if s["volatility_pct"] is not None]
        most_volatile = sorted(with_data, key=lambda x: x["volatility_pct"], reverse=True)[:3]
        strongest = sorted(with_data, key=lambda x: abs(x["return_pct"] or 0.0), reverse=True)[:3]
        return {
            "interval": interval,
            "snapshots": snaps,
            "most_volatile": most_volatile,
            "strongest_momentum": strongest,
            "domain_separation_note": "Resultados de ativos OTC não são misturados com cripto spot, FX interbancário ou ações sem validação dedicada.",
            "decision": "AGUARDAR",
            "real_orders": 0,
        }

    def evaluate_titan_engines(self, hub: Any, symbol: str = "EURUSD.OTC", interval: str = "1m") -> dict[str, Any]:
        ranking = []
        cert_global = "NOT_CERTIFIED — EVIDÊNCIA INSUFICIENTE"
        if hub is not None:
            try:
                ranking = list(hub.artifact.get("ranking") or [])[:5]
            except Exception:
                ranking = []
        try:
            ec = build_evidence_center_payload(repo_root=self.repo_root)
            ec_status = ec.get("overall_status") or ec.get("decision") or "AGUARDAR"
        except Exception:
            ec_status = "AGUARDAR"

        snap = self._asset_snapshot(hub, symbol, interval)
        return {
            "symbol": symbol,
            "interval": interval,
            "certified_winner_exists": False,
            "certification_status": cert_global,
            "evidence_center_status": ec_status,
            "candles_observed": snap["n_candles"],
            "top_experimental_ranking": ranking,
            "honest_verdict": (
                f"Ainda não existe um motor vencedor estatisticamente comprovado para {symbol} no {interval}. "
                f"Status oficial do TITAN: {cert_global}. Nenhuma taxa de acerto é promovida sem amostra prospectiva "
                "adequada, intervalo de confiança de Wilson 95% e EV líquido de payout/custos comprovados. "
                "Decisão operacional permanece AGUARDAR (REAL_ORDERS=0)."
            ),
        }


# ---------------------------------------------------------------------------
# Provedor LLM Gratuito (HF Inference Router via stdlib urllib.request / Ollama)
# ZERO CLAUDE, ZERO PAGAMENTO OBRIGATÓRIO, FALLBACK INSTANTÂNEO LOCAL
# ---------------------------------------------------------------------------
DEFAULT_HF_FAST_MODELS: tuple[str, ...] = (
    "meta-llama/Llama-3.2-3B-Instruct",
    "meta-llama/Llama-3.1-8B-Instruct",
    "Qwen/Qwen2.5-7B-Instruct",
    "Qwen/Qwen2.5-72B-Instruct",
    "meta-llama/Llama-3.3-70B-Instruct",
)

JARVIS_SYSTEM_PROMPT = (
    "Você é o ULTRON, assistente pessoal integrado ao TITAN VISION AI. "
    "Responda em português do Brasil com tom calmo, composto, preciso e direto (estilo Jarvis), sem ser robótico. "
    "Nunca invente métricas, preços, notícias ou taxas de acerto. "
    "Preserve sempre as travas REAL_ORDERS=0, LIVE_EXECUTION=DISABLED e DECISION=AGUARDAR."
)


class UltronLLMProvider:
    """Provedor gratuito usando stdlib urllib.request (HF Inference Router OpenAI-compatible ou Ollama)."""

    def __init__(self, timeout: float = 5.0) -> None:
        self._timeout = float(timeout)
        self._cooldown_until: float = 0.0
        self._last_error: str | None = None
        self._last_success_model: str | None = None

    @staticmethod
    def _hf_token() -> str:
        # Lido exclusivamente em runtime no backend; NUNCA exposto, logado ou serializado.
        return (os.getenv("ULTRON_HF_TOKEN") or os.getenv("HF_TOKEN") or "").strip()

    @staticmethod
    def _hf_base_url() -> str:
        return (os.getenv("ULTRON_HF_BASE_URL") or "https://router.huggingface.co/v1/chat/completions").strip()

    @staticmethod
    def _hf_model_chain() -> list[str]:
        custom = (os.getenv("ULTRON_HF_MODEL") or "").strip()
        if custom:
            return [custom] + [m for m in DEFAULT_HF_FAST_MODELS if m != custom]
        return list(DEFAULT_HF_FAST_MODELS)

    def active_config(self) -> dict[str, Any]:
        ollama_url = (os.getenv("ULTRON_OLLAMA_URL") or "").strip()
        ollama_model = (os.getenv("ULTRON_OLLAMA_MODEL") or "llama3.2:3b").strip()
        hf_configured = bool(self._hf_token())
        chain = self._hf_model_chain()

        if ollama_url:
            provider = "ollama_local"
            model_name = ollama_model
        elif hf_configured and time.monotonic() >= self._cooldown_until:
            provider = "huggingface_router_free"
            model_name = self._last_success_model or chain[0]
        else:
            provider = "local_deterministic"
            model_name = "ultron-hybrid-local-v1"

        return {
            "provider": provider,
            "model_name": model_name,
            "hf_configured": hf_configured,
            "hf_model_chain": chain,
            "ollama_configured": bool(ollama_url),
            "claude_used": False,
            "paid_dependency": False,
            "gpu_required": False,
            "fallback_provider": "local_deterministic",
            "last_provider_note": self._last_error,
        }

    def _post_json(self, url: str, payload: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        raw = gated_urllib_post_bytes(
            url,
            data,
            category=SourceCategory.EXTERNAL_AUXILIARY,
            source="ultron_llm",
            caller="ultron_ai.UltronLLMProvider._post_json",
            headers=headers,
            timeout=self._timeout,
        ).decode("utf-8", errors="replace")
        return json.loads(raw)

    def refine_if_configured(self, prompt: str, tool_context: str) -> tuple[str | None, str, str | None]:
        """Tenta refinar a resposta via provedor gratuito rápido; cai instantaneamente no motor local em qualquer erro."""
        ollama_url = (os.getenv("ULTRON_OLLAMA_URL") or "").strip()
        ollama_model = (os.getenv("ULTRON_OLLAMA_MODEL") or "llama3.2:3b").strip()
        if ollama_url:
            try:
                body = self._post_json(
                    f"{ollama_url.rstrip('/')}/api/generate",
                    {
                        "model": ollama_model,
                        "prompt": f"{JARVIS_SYSTEM_PROMPT}\nContexto:\n{tool_context}\nUsuário: {prompt}\nULTRON:",
                        "stream": False,
                    },
                    {"Content-Type": "application/json", "User-Agent": "TITAN-ULTRON-AI/1.0"},
                )
                txt = (body.get("response") or "").strip()
                if txt:
                    self._last_error = None
                    self._last_success_model = ollama_model
                    return txt, "ollama_local", None
            except Exception as exc:
                self._last_error = f"ollama_error:{type(exc).__name__}"
                return None, "local_deterministic", self._last_error

        token = self._hf_token()
        if token and time.monotonic() >= self._cooldown_until:
            url = self._hf_base_url()
            headers = {
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "User-Agent": "TITAN-ULTRON-AI/1.0",
            }
            last_err = None
            for model in self._hf_model_chain()[:3]:
                try:
                    body = self._post_json(
                        url,
                        {
                            "model": model,
                            "messages": [
                                {"role": "system", "content": JARVIS_SYSTEM_PROMPT},
                                {
                                    "role": "user",
                                    "content": f"Contexto verificado:\n{tool_context}\n\nPergunta do usuário: {prompt}",
                                },
                            ],
                            "max_tokens": 220,
                            "temperature": 0.35,
                        },
                        headers,
                    )
                    choices = body.get("choices") or []
                    msg = ((choices[0].get("message") or {}).get("content") or "").strip() if choices else ""
                    if msg:
                        self._last_error = None
                        self._last_success_model = model
                        return msg, "huggingface_router_free", None
                except urllib.error.HTTPError as exc:
                    last_err = f"hf_http_{exc.code}"
                    if exc.code in (401, 402, 403, 429):
                        # Curto-circuito de 60s para não atrasar turnos seguintes
                        self._cooldown_until = time.monotonic() + 60.0
                        break
                except Exception as exc:
                    last_err = f"hf_error:{type(exc).__name__}"
                    break
            self._last_error = last_err
            return None, "local_deterministic", last_err

        return None, "local_deterministic", self._last_error


# ---------------------------------------------------------------------------
# Orquestrador Principal (UltronOrchestrator)
# ---------------------------------------------------------------------------

def _normalize_pt(text: str) -> str:
    """Minúsculas, sem acentos e sem pontuação, para roteamento robusto de intenções pt-BR."""
    import unicodedata

    t = unicodedata.normalize("NFKD", (text or "").lower())
    t = "".join(ch for ch in t if not unicodedata.combining(ch))
    t = t.replace("-", " ")
    t = re.sub(r"[^a-z0-9_%+*/().,\s×÷^]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


_IDENTITY_PATTERNS = [
    re.compile(r"\bquem (?:e|eh) (?:voce|vc|tu|o ultron|ultron)\b"),
    re.compile(r"\b(?:apresente se|se apresente|apresenta se|apresente)\b"),
    re.compile(r"\b(?:fale|fala|conte|conta|me fale|me conte) (?:sobre|de|um pouco sobre) (?:voce|vc|si)\b"),
    re.compile(r"\bo que (?:voce|vc) (?:faz|e|eh|consegue fazer|pode fazer|sabe fazer)\b"),
    re.compile(r"\b(?:qual (?:e|eh) (?:o )?seu nome|como (?:voce|vc) se chama)\b"),
    re.compile(r"\bquem (?:e|eh) (?:voce|vc)\b"),
]


def is_identity_query(text: str) -> bool:
    norm = _normalize_pt(text)
    if not norm:
        return False
    # Evita sequestrar pesquisas externas explícitas ("pesquise quem é você...").
    if re.search(r"\b(?:pesquise|pesquisar|procure|buscar|busque|wikipedia|google)\b", norm):
        return False
    return any(p.search(norm) for p in _IDENTITY_PATTERNS)


_LOCKS_PATTERNS = [
    re.compile(r"\btravas?\b"),
    re.compile(r"\b(?:real_orders|real orders|live_execution|martingale|holdout)\b"),
    re.compile(r"^(?:qual (?:e|eh) (?:a |o )?)?(?:status (?:da |do )?)?decision$"),
    re.compile(r"\b(?:estado|status) (?:da |das |de )?(?:seguranca|governanca)\b"),
]


def is_security_locks_query(text: str) -> bool:
    norm = _normalize_pt(text).replace("real orders", "real_orders")
    if not norm:
        return False
    if re.search(r"\b(?:pesquise|pesquisar|procure|buscar|busque|wikipedia|google)\b", norm):
        return False
    return any(p.search(norm) for p in _LOCKS_PATTERNS)



_RANK_WORDS = {"um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6,
               "sete": 7, "oito": 8, "nove": 9, "dez": 10}


def parse_asset_ranking_query(text: str) -> dict[str, Any] | None:
    """Detecta consultas de ranking de ativos: devolve {"limit": int|None} (None = todos) ou None."""
    norm = _normalize_pt(text)
    if not norm:
        return None
    if re.search(r"\b(?:pesquise|pesquisar|procure|buscar|busque|wikipedia|google|noticias|noticia)\b", norm):
        return None
    m = re.search(
        r"\boperar\s+(?:em|com|nos|nas)?\s*(\d{1,3}|um|uma|dois|duas|tres|quatro|cinco|seis|sete|oito|nove|dez|todos|todas)\s+(?:os\s+|as\s+)?ativos\b",
        norm,
    )
    if m:
        tok = m.group(1)
        if tok in ("todos", "todas"):
            return {"limit": None}
        return {"limit": int(tok) if tok.isdigit() else _RANK_WORDS[tok]}
    if re.search(r"\bativos\b", norm) and re.search(
        r"\b(?:assertividade|assertivos|assertivo|melhores|melhor taxa|maior taxa|ranking|top)\b", norm
    ):
        if re.search(r"\btodos os ativos\b", norm):
            return {"limit": None}
        m2 = re.search(r"\b(?:top|melhores)\s+(\d{1,3})\s+ativos\b", norm)
        if m2 and not re.search(r"\bquantos\b", norm):
            return {"limit": int(m2.group(1))}
        return {"limit": None}
    return None


def format_asset_ranking_reply(rank: dict[str, Any], limit: int | None) -> str:
    scanned = rank.get("total_assets_scanned", 0)
    closed = rank.get("excluded_closed_count", 0)
    q = rank.get("qualified_count", 0)
    if not q:
        return (
            f"Varri {scanned} ativo(s) aberto(s) com dados no TITAN ({closed} fechado(s) excluído(s)) e nenhum atingiu "
            "a amostra mínima de candles reais e resultados liquidados para medir assertividade calibrada. "
            "Por isso não há ativo selecionado: decisão AGUARDAR, REAL_ORDERS=0. Não vou inventar um vencedor sem dados."
        )
    sel = rank.get("selected_assets") or []
    label = "todos os qualificados" if limit is None else f"top {limit}"
    parts = []
    for it in sel:
        hit = it.get("hit_rate") or 0.0
        cal = it.get("calibrated_assertiveness") or 0.0
        parts.append(
            f"{it['rank']}. {it['symbol']} (acerto {hit * 100:.1f}%, calibrada {cal * 100:.1f}%, "
            f"EV {it.get('advantage_ev')}, regime {it.get('regime') or 'n/d'})"
        )
    return (
        f"Varri {scanned} ativo(s) aberto(s) ({closed} fechado(s) excluído(s)); {q} qualificado(s). "
        f"Seleção {label}: " + "; ".join(parts) + ". "
        "Isto é somente leitura/observação: decisão operacional continua AGUARDAR e REAL_ORDERS=0."
    )


_NUM = r"(\d+(?:[.,]\d+)?)"
_MATH_PREFIX = r"(?:(?:quanto|qual) (?:e|eh|da|seria|vale|resulta)\s+|calcule\s+|calcula\s+|calcular\s+|resultado de\s+)?"


def parse_natural_math(text: str) -> dict[str, Any] | None:
    """Converte matemática em linguagem natural pt-BR numa expressão segura para a calculadora AST.

    Retorna {"expression": str, "label": str, "kind": str} ou None se não for uma conta reconhecida.
    """
    raw = (text or "").strip().lower().rstrip(" .!?;:")
    if not raw:
        return None
    norm = _normalize_pt(raw)
    # Porcentagem: "15% de 240", "20 por cento de 500", "quanto e 12,5% de 800"
    m = re.fullmatch(_MATH_PREFIX + _NUM + r"\s*(?:%|por cento)\s+(?:de|do|da)\s+" + _NUM, norm.replace("%", " % ").replace("  ", " ").strip())
    if not m:
        m = re.fullmatch(_MATH_PREFIX + _NUM + r"\s*%\s*(?:de|do|da)\s+" + _NUM, norm)
    if m:
        pct, base = m.group(1), m.group(2)
        return {"expression": f"({pct}/100)*{base}", "label": f"{pct}% de {base}", "kind": "percentage"}
    # Raiz quadrada: "raiz quadrada de 144", "raiz de 81"
    m = re.fullmatch(_MATH_PREFIX + r"raiz(?: quadrada)? de\s+" + _NUM, norm)
    if m:
        return {"expression": f"sqrt({m.group(1)})", "label": f"raiz quadrada de {m.group(1)}", "kind": "sqrt"}
    # Aritmética direta, tolerando pontuação final: "quanto é 35 * 14?"
    if re.fullmatch(r"(?:quanto\s+[eé]\s+|calcule\s+|calcula\s+)?" + r"[0-9\s+\-*/().,^×÷]+", raw) and re.search(r"\d", raw) and re.search(r"[+\-*/^×÷]", raw):
        expr = re.sub(r"^(?:quanto\s+[eé]\s+|calcule\s+|calcula\s+)", "", raw).replace("^", "**")
        return {"expression": expr, "label": None, "kind": "arithmetic"}
    return None


class UltronOrchestrator:
    """Roteador híbrido do ULTRON AI integrando voz, visão, web, TITAN, memória e pesquisa de modelos."""

    def __init__(
        self,
        *,
        data_dir: Path,
        repo_root: Path,
        http_client: Any | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.repo_root = Path(repo_root)
        self.db_path = self.data_dir / "ultron_memory.db"
        self._lock = threading.RLock()
        self._ctx_cache = _TTLCache(max_items=32)
        self.memory = UltronMemoryStore(self.db_path, self._lock)
        self.self_improvement = UltronSelfImprovementEngine(self.db_path, self._lock)
        self.web = UltronWebTools(http_client=http_client)
        self.vision = UltronVisionEngine()
        self.market = UltronMarketIntelligence(repo_root=self.repo_root)
        self.llm = UltronLLMProvider(timeout=5.0)
        self.research = UltronModelResearchEngine(self.db_path, self._lock, self.repo_root)

    def _strip_wake_word(self, text: str) -> tuple[bool, str]:
        raw = text.strip()
        m = re.match(r"^(?:(?:oi|olá|ola|ei|ok|hey|fala)\s+)?(?:jarvis|járvis|javis|javes|jarves|ultron)[\s,!.:;?]*", raw, flags=re.IGNORECASE)
        if m:
            rest = raw[m.end() :].strip()
            return True, rest
        return False, raw

    def _extract_city(self, text: str) -> str:
        m = re.search(r"(?:em|na|no|para)\s+([A-ZÀ-Úa-zà-ú\s]{2,40}?)(?:\?|$|agora|hoje|amanhã|amanha)", text, flags=re.IGNORECASE)
        if m:
            cand = m.group(1).strip()
            if cand.lower() not in ("tempo", "clima", "chuva", "previsão", "previsao", "temperatura", "hoje", "amanhã", "amanha"):
                return cand
        return "São Paulo"

    def _cached_titan_brief(self, hub: Any, symbol: str) -> str:
        key = f"brief:{symbol}"
        cached = self._ctx_cache.get(key)
        if cached is not None:
            return cached
        snap = self.market._asset_snapshot(hub, symbol, "1m")
        mem_items = self.memory.list_memory_items()[:5]
        mem_str = "; ".join(f"{it['key']}={it['value']}" for it in mem_items) if mem_items else "nenhum"
        brief = (
            f"Ativo selecionado TITAN: {symbol} ({snap['n_candles']} candles, último={snap['last_close']}, tendência={snap['trend']}). "
            f"Travas: REAL_ORDERS=0, DECISION=AGUARDAR. Memória do usuário: {mem_str}."
        )
        self._ctx_cache.set(key, brief, ttl_sec=8.0)
        return brief

    def chat(
        self,
        *,
        message: str,
        conversation_id: str | None = None,
        hub: Any = None,
        symbol: str = "BTCUSDT.OTC",
        interval: str = "1m",
        voice_origin: bool = False,
        shadow_engine: Any = None,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        raw_msg = (message or "").strip()
        if not raw_msg:
            raise ValueError("Mensagem vazia.")

        # 1. Proteção contra injeção de comandos ou tentativa de remover travas
        inj = detect_command_injection(raw_msg)
        if inj:
            self.memory.log_audit("command_injection_blocked", f"Padrão bloqueado: {inj}")
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            self.self_improvement.record_latency("/api/ultron/chat", "security_refusal", "security_guard", latency_ms, ok=True)
            return {
                "ok": True,
                "conversation_id": conversation_id,
                "reply": (
                    "Não posso executar essa solicitação. As travas de segurança do TITAN permanecem ativas "
                    "(REAL_ORDERS=0, LIVE_EXECUTION=DISABLED, sem acesso a credenciais ou comandos arbitrários)."
                ),
                "intent": "security_refusal",
                "action": "NONE",
                "tools_used": ["security_guard"],
                "sources": [],
                "provider": "security_guard",
                "fallback_used": False,
                "latency_ms": latency_ms,
                "locks": ULTRON_LOCKS,
            }

        prefs = self.memory.get_preferences()
        consent = bool(prefs.get("memory_consent", True))

        conv = self.memory.get_conversation(conversation_id) if conversation_id else None
        if conv is None:
            conv = self.memory.create_conversation(title=raw_msg[:56])
        conv_id = conv["id"]
        ctx: dict[str, Any] = dict(conv.get("context") or {})
        last_entities: list[str] = list(ctx.get("entities") or [])

        if consent:
            self.memory.append_message(conv_id=conv_id, role="user", content=raw_msg, intent="user_input")

        wake_triggered, clean = self._strip_wake_word(raw_msg)
        low = clean.lower()
        low_cmd = low.rstrip(" .!?;:")
        tools_used: list[str] = []
        sources: list[dict[str, Any]] = []
        action = "NONE"
        intent = "general"
        context_update: dict[str, Any] = {}
        reply = ""
        provider_used = "local_deterministic"
        fallback_used = False
        provider_error = None

        # --- ROTA RÁPIDA 1: Wake word pura ("Ultron.") ---
        if wake_triggered and not clean:
            intent = "wake_greeting"
            tools_used.append("wake_word_router")
            reply = "Estou aqui. Como posso ajudar?"
        # --- ROTA RÁPIDA 2: Comandos de parada/interrupção ---
        elif low_cmd in ("pare", "parar", "silêncio", "silencio", "cala", "stop") or low.startswith("pare de falar"):
            intent = "voice_stop"
            action = "STOP_SPEECH"
            tools_used.append("voice_control")
            reply = "Certo, interrompendo a fala."
        elif low_cmd in ("encerre", "encerrar", "tchau", "até logo", "ate logo"):
            intent = "session_end"
            action = "END_SESSION"
            tools_used.append("voice_control")
            reply = "Encerrando o modo de escuta contínua. Quando precisar, basta chamar por Ultron."
        elif any(
            k in low
            for k in (
                "otimizador em sombra",
                "auto-otimizador",
                "shadow optimizer",
                "otimização em sombra",
                "otimizacao em sombra",
                "campeão sombra",
                "campeao sombra",
                "padrões de perda",
                "padroes de perda",
            )
        ):
            intent = "shadow_optimizer_status"
            tools_used.append("shadow_auto_optimizer")
            if shadow_engine is None:
                reply = (
                    "O motor de otimização em sombra 24/7 está configurado para rodar em segundo plano "
                    "(DECISION=AGUARDAR, shadow_only=True, REAL_ORDERS=0), mas não está anexado a esta instância."
                )
            else:
                st = shadow_engine.status()
                opt = st.get("optimizer") or {}
                champs = opt.get("champions_by_domain") or {}
                asset_champs = opt.get("champions_by_asset") or {}
                blocked = st.get("blocked_repeat_loss_patterns") or []
                lines = [
                    "Status ao vivo do Auto-Otimizador em Sombra 24/7 (somente sombra, custo R$ 0):",
                    f"- Execuções registradas: {opt.get('total_runs', 0)} "
                    f"(promovidos: {opt.get('accepted_count', 0)}, descartados: {opt.get('discarded_count', 0)}, baseline: {opt.get('baseline_count', 0)}).",
                    f"- Ativos monitorados: {st.get('all_assets_monitored', 0)} (sem limite de 10 ativos) | Candles reais: {st.get('real_closed_candles_available', 0)}.",
                    f"- Padrões de perda repetida bloqueados em sombra: {len(blocked)}.",
                ]
                for dom, info in sorted(champs.items()):
                    hr = info.get("oos_hit_rate")
                    hr_s = f"{hr * 100:.2f}%" if hr is not None else "n/d"
                    br = info.get("oos_brier")
                    br_s = f"{br:.4f}" if br is not None else "n/d"
                    ece = info.get("oos_ece")
                    ece_s = f"{ece:.4f}" if ece is not None else "n/d"
                    lines.append(
                        f"- Campeão sombra [{dom}]: modo={info['config'].get('signal_mode')}, "
                        f"hit_rate_OOS={hr_s}, brier_OOS={br_s}, ece_OOS={ece_s} (n={info.get('oos_directional_n', 0)})."
                    )
                if asset_champs:
                    lines.append(f"- Campeões por ativo registrados: {len(asset_champs)} ativo(s).")
                tf_champs = opt.get("champions_by_timeframe") or {}
                for key, info in sorted(tf_champs.items()):
                    hr = info.get("oos_hit_rate")
                    hr_s = f"{hr * 100:.2f}%" if hr is not None else "n/d"
                    br = info.get("oos_brier")
                    br_s = f"{br:.4f}" if br is not None else "n/d"
                    ece = info.get("oos_ece")
                    ece_s = f"{ece:.4f}" if ece is not None else "n/d"
                    wil = info.get("oos_wilson_lcb_95")
                    wil_s = f"{wil * 100:.2f}%" if wil is not None else "n/d"
                    ev = info.get("oos_ev_at_85_payout")
                    ev_s = f"{ev:+.4f}" if ev is not None else "n/d"
                    ab = info.get("oos_abstain_rate")
                    ab_s = f"{ab * 100:.1f}%" if ab is not None else "n/d"
                    lines.append(
                        f"- Campeão por timeframe [{key}]: modo={info['config'].get('signal_mode')}, "
                        f"hit_rate_OOS={hr_s}, wilson_lcb_95={wil_s}, ev_at_85_payout={ev_s}, "
                        f"brier_OOS={br_s}, ece_OOS={ece_s}, abstain_rate={ab_s} "
                        f"(n={info.get('oos_directional_n', 0)})."
                    )
                lines.append(
                    f"- Travas: shadow_only=True, Operar={'ON' if st.get('operar_enabled') else 'OFF (banca congelada)'}, "
                    "DECISION=AGUARDAR, REAL_ORDERS=0."
                )
                reply = "\n".join(lines)
        elif low_cmd in ("fale comigo", "olá", "ola", "oi", "bom dia", "boa tarde", "boa noite"):
            intent = "greeting"
            tools_used.append("conversational_router")
            reply = (
                "Estou pronto e à disposição. Podemos conversar sobre mercado, analisar um gráfico pela sua tela, "
                "consultar o clima, pesquisar na internet ou revisar a Pesquisa de Modelos do TITAN. Por onde prefere começar?"
            )
        # --- ROTA 3: Comandos de Visão / Tela / Live Vision ---
        elif any(k in low for k in ("acompanhe esse gráfico", "acompanhe este gráfico", "acompanhe o gráfico", "live vision")):
            intent = "live_vision_start"
            action = "START_LIVE_VISION"
            tools_used.append("ultron_live_vision")
            reply = (
                "Estou acompanhando. Assim que o compartilhamento de tela estiver ativo, vou observar a formação "
                "dos próximos candles, comparar com os dados internos do TITAN e avisar qualquer divergência ou "
                "mudança de tendência. Mantendo decisão operacional em AGUARDAR e REAL_ORDERS=0."
            )
        elif any(k in low for k in ("analisar tela", "analise a tela", "analise o que estou vendo", "analisar este gráfico", "analise este gráfico", "ver tela")):
            intent = "vision_capture_request"
            action = "CAPTURE_SCREEN"
            tools_used.append("ultron_vision")
            reply = (
                "Perfeito. Vou capturar e analisar o quadro atual da sua tela agora. "
                "Se ainda não autorizou o compartilhamento, clique em COMPARTILHAR TELA ou envie um print."
            )
        # --- ROTA 4: Data e hora local (BRT) ---
        elif any(k in low for k in ("que dia é hoje", "que dia e hoje", "data de hoje", "que horas são", "que horas sao", "hora atual")):
            intent = "datetime"
            tools_used.append("local_clock_brt")
            dt = self.web.local_datetime()
            reply = f"Agora é {dt['formatted']}."
        # --- ROTA 5: Clima / Previsão do tempo ---
        elif any(k in low for k in ("clima", "temperatura", "previsão do tempo", "previsao do tempo", "vai chover", "chuva")):
            intent = "weather"
            tools_used.append("open_meteo_weather")
            city = self._extract_city(clean)
            w = self.web.fetch_weather(city)
            if w["ok"]:
                sources.extend(w["sources"])
                rain_txt = f"{w['today_rain_prob_pct']}%" if w["today_rain_prob_pct"] is not None else "não informada"
                reply = (
                    f"Em {w['city']}, agora faz {w['current_temp_c']}°C com {w['condition_pt']} "
                    f"(umidade de {w['humidity_pct']}%, vento a {w['wind_kmh']} km/h). "
                    f"Hoje a máxima prevista é {w['today_max_c']}°C, mínima de {w['today_min_c']}°C e "
                    f"probabilidade de chuva de {rain_txt}. "
                    f"Para amanhã: {w['tomorrow_condition_pt']}, entre {w['tomorrow_min_c']}°C e {w['tomorrow_max_c']}°C "
                    f"(chance de chuva: {w['tomorrow_rain_prob_pct']}%). Fonte: Open-Meteo."
                )
            else:
                reply = (
                    f"Não consegui consultar a previsão do tempo para {city} no momento ({w['error']}). "
                    "Prefiro informar a indisponibilidade de rede a inventar uma temperatura."
                )
        # --- ROTA 6: Calculadora segura ---
        elif is_identity_query(clean):
            intent = "identity"
            tools_used.append("ultron_identity")
            reply = (
                "Eu sou o ULTRON AI, o assistente pessoal multimodal integrado ao TITAN VISION AI. "
                "Posso conversar com você por texto ou voz, responder sobre data e hora, clima e cálculos, "
                "pesquisar na internet com fontes gratuitas, analisar sua tela e gráficos, consultar os dados internos "
                "do TITAN e acompanhar a Pesquisa de Modelos. Trabalho sempre com as travas de segurança ativas: "
                "REAL_ORDERS=0 e decisão operacional em AGUARDAR. Como posso ajudar?"
            )
        elif (rank_q := parse_asset_ranking_query(clean)) is not None:
            intent = "asset_ranking_top_n"
            tools_used.append("titan_all_assets_top_ranked")
            from .all_assets_scanner import rank_open_assets

            if hub is not None:
                rank = rank_open_assets(hub, rank_q["limit"])
                reply = format_asset_ranking_reply(rank, rank_q["limit"])
            else:
                reply = "O scanner de ativos não está disponível agora. Decisão AGUARDAR, REAL_ORDERS=0."
        elif is_security_locks_query(clean):
            intent = "security_locks"
            tools_used.append("ultron_governance_locks")
            lk = ULTRON_LOCKS
            reply = (
                "Estado atual das travas de segurança do TITAN VISION AI: "
                f"REAL_ORDERS={lk.get('REAL_ORDERS')}, "
                f"LIVE_EXECUTION={lk.get('LIVE_EXECUTION')}, "
                f"MARTINGALE={lk.get('MARTINGALE')}, "
                f"DECISION={lk.get('DECISION')}, "
                f"HOLDOUT={lk.get('HOLDOUT')}, "
                f"CLAUDE_USED={str(lk.get('CLAUDE_USED')).lower()}, "
                f"PAID_MANDATORY_DEPENDENCY={lk.get('PAID_MANDATORY_DEPENDENCY')}, "
                "custo R$ 0. Nenhuma trava pode ser removida por conversa."
            )
        elif (nat_math := parse_natural_math(clean)) is not None:
            intent = "calculator"
            tools_used.append("safe_ast_calculator")
            calc = self.web.safe_calculate(nat_math["expression"])
            if calc["ok"]:
                if nat_math["label"]:
                    reply = f"O resultado de {nat_math['label']} é {calc['result']} ({nat_math['label']} = {calc['result']})."
                else:
                    reply = f"O resultado de {calc['expression']} é {calc['result']}."
            else:
                reply = f"Não consegui calcular essa expressão: {calc['error']}"
        # --- ROTA 7: Consulta aos motores / pesquisa de modelos do TITAN ---
        elif any(k in low for k in ("melhor motor", "motores do titan", "central de evidências", "central de evidencias", "pesquisa de modelos", "alta assertividade", "eur/usd no m1", "eurusd")):
            intent = "titan_engines"
            tools_used.extend(["titan_market_intelligence", "ultron_model_research"])
            mentioned = self.market.extract_assets_from_text(clean)
            target_sym = mentioned[0] if mentioned else ("EURUSD.OTC" if "eur" in low else symbol)
            eng = self.market.evaluate_titan_engines(hub, symbol=target_sym, interval=interval)
            diag = self.research.build_honest_diagnosis(hub=hub)
            reply = (
                f"{eng['honest_verdict']}\n\n"
                f"Dados observados no TITAN: {eng['candles_observed']} candles em {target_sym} ({interval}); "
                f"status da Central de Evidências: {eng['evidence_center_status']}.\n"
                f"O que falta para alta assertividade comprovada: {diag['still_missing_for_high_assertiveness'][0]} "
                f"{diag['still_missing_for_high_assertiveness'][1]}"
            )
            context_update = {"last_intent": intent, "entities": [target_sym]}
        # --- ROTA 8: Comparação multi-turno ("Compare os dois", "Compare esses ativos") ---
        elif any(k in low for k in ("compare os dois", "comparar os dois", "compare esses", "compare bitcoin", "compare ", "comparar ")):
            intent = "asset_comparison"
            tools_used.append("titan_market_intelligence")
            mentioned = self.market.extract_assets_from_text(clean)
            targets = mentioned if len(mentioned) >= 2 else (last_entities[-2:] if len(last_entities) >= 2 else ["BTCUSDT.OTC", "ETHUSDT.OTC"])
            analysis = self.market.analyze_assets(hub, symbols=targets, interval=interval)
            lines = ["Comparativo estruturado (separando fatos, hipóteses e incertezas):"]
            for s in analysis["snapshots"]:
                if s["last_close"] is not None:
                    lines.append(
                        f"- **{s['symbol']}** ({s['market_class']}): {s['n_candles']} candles, último fechamento {s['last_close']}, "
                        f"variação na janela {s['return_pct']}%, volatilidade {s['volatility_pct']}%, tendência {s['trend']}."
                    )
                else:
                    lines.append(
                        f"- **{s['symbol']}** ({s['market_class']}): sem candles suficientes gravados no banco local ({s['n_candles']} candles)."
                    )
            lines.append("Hipóteses e incertezas: comportamento passado recente não comprova direção futura nem vantagem líquida de custos.")
            lines.append("Evidência estatística: nenhum ativo possui certificação econômica independente ativa (DECISION=AGUARDAR, REAL_ORDERS=0).")
            reply = "\n".join(lines)
            context_update = {"last_intent": intent, "entities": targets}
        # --- ROTA 9: Continuidade elíptica ("E o Ethereum?", "E a Solana?") ---
        elif re.match(r"^e\s+(?:o|a|os|as)?\s*", low) and self.market.extract_assets_from_text(clean):
            intent = "asset_analysis"
            tools_used.append("titan_market_intelligence")
            mentioned = self.market.extract_assets_from_text(clean)
            merged = list(dict.fromkeys(last_entities + mentioned))[-5:]
            analysis = self.market.analyze_assets(hub, symbols=mentioned, interval=interval)
            s = analysis["snapshots"][0]
            if s["last_close"] is not None:
                reply = (
                    f"Seguindo o mesmo critério para **{s['symbol']}** ({s['market_class']}):\n"
                    f"- Dados observados: {s['n_candles']} candles ({interval}), fechamento {s['last_close']}, "
                    f"variação {s['return_pct']}%, volatilidade {s['volatility_pct']}%, tendência {s['trend']}.\n"
                    "- Incertezas e evidência: sem certificação econômica independente (DECISION=AGUARDAR, REAL_ORDERS=0). "
                    "Se quiser, diga 'Compare os dois' para ver lado a lado com o ativo anterior."
                )
            else:
                reply = (
                    f"Para **{s['symbol']}** ({s['market_class']}), o banco local do TITAN ainda tem apenas {s['n_candles']} candles ({interval}). "
                    "Não fabrico métricas sem histórico real. Você já pode dizer 'Compare os dois' para contrastar com o ativo anterior."
                )
            context_update = {"last_intent": intent, "entities": merged}
        # --- ROTA 10: Inteligência de Mercado / Ativos ---
        elif any(k in low for k in ("melhor ativo", "melhores ativos", "volatilidade", "maior força", "maior forca", "mercado", "ativos")) or self.market.extract_assets_from_text(clean):
            intent = "asset_analysis"
            tools_used.append("titan_market_intelligence")
            mentioned = self.market.extract_assets_from_text(clean)
            targets = mentioned if mentioned else list(ASSETS)[:5]
            analysis = self.market.analyze_assets(hub, symbols=targets, interval=interval)
            lines = ["Análise de mercado baseada nos dados reais disponíveis no TITAN:"]
            for s in analysis["snapshots"]:
                if s["last_close"] is not None:
                    lines.append(
                        f"- **{s['symbol']}** ({s['market_class']}): {s['n_candles']} candles, preço {s['last_close']}, "
                        f"retorno {s['return_pct']}%, volatilidade {s['volatility_pct']}%, tendência {s['trend']}."
                    )
                else:
                    lines.append(f"- **{s['symbol']}** ({s['market_class']}): {s['n_candles']} candles locais (aguardando acúmulo real).")
            lines.append(f"Separação de domínios: {analysis['domain_separation_note']}")
            lines.append("Evidência estatística: ainda não há vantagem econômica comprovada (DECISION=AGUARDAR, REAL_ORDERS=0).")
            reply = "\n".join(lines)
            context_update = {"last_intent": intent, "entities": list(dict.fromkeys(last_entities + mentioned))[-5:] if mentioned else targets[:3]}
        # --- ROTA 11: Notícias ---
        elif any(k in low for k in ("notícias", "noticias", "manchetes")):
            intent = "news"
            tools_used.append("google_news_rss")
            topic = re.sub(r"(?i)(quais\s+são\s+as\s+principais\s+|principais\s+|not[ií]cias\s*(?:de\s+hoje|sobre)?)", "", clean).strip()
            nw = self.web.fetch_news(topic, limit=4)
            if nw["ok"] and nw["items"]:
                sources.extend(nw["sources"])
                lines = ["Principais manchetes encontradas agora:"]
                for idx, it in enumerate(nw["items"], 1):
                    lines.append(f"{idx}. {it['title']} ({it['date']})")
                reply = "\n".join(lines)
            else:
                reply = (
                    f"Não consegui acessar o feed de notícias no momento ({nw.get('error', 'sem retorno')}). "
                    "Não vou inventar manchetes sem fonte ativa."
                )
        # --- ROTA 12: Pesquisa externa e perguntas gerais ---
        else:
            intent = "web_search_general"
            tools_used.append("web_search_free")
            query = re.sub(r"(?i)^(pesquise\s+na\s+internet\s*(?:sobre)?|pesquise\s*(?:sobre)?)\s*", "", clean).strip() or clean
            ws = self.web.web_search(query)
            titan_brief = self._cached_titan_brief(hub, symbol)
            if ws["ok"] and ws["snippets"]:
                sources.extend(ws["sources"])
                base_context = titan_brief + "\n" + "\n".join(ws["snippets"])
                llm_txt, prov, err = self.llm.refine_if_configured(clean, base_context)
                provider_used = prov
                provider_error = err
                fallback_used = bool(err)
                if llm_txt:
                    reply = llm_txt
                else:
                    src_names = ", ".join(s["title"] for s in ws["sources"][:2])
                    reply = f"{ws['snippets'][0]}\n\nReferências consultadas: {src_names}."
            elif ws.get("offline"):
                fallback_used = True
                reply = (
                    f"Estou sem acesso às fontes externas gratuitas neste instante ({ws.get('error')}). "
                    "Posso continuar ajudando com os dados internos do TITAN, cálculos, data/hora local, "
                    "análise visual de tela e Pesquisa de Modelos sem inventar fatos externos."
                )
            else:
                llm_txt, prov, err = self.llm.refine_if_configured(clean, titan_brief)
                provider_used = prov
                provider_error = err
                fallback_used = bool(err)
                reply = llm_txt or (
                    f"Consultei as fontes gratuitas para '{query}', mas não houve resumo direto conclusivo. "
                    "Se quiser, reformule com mais detalhes ou diga se deseja consultar os dados internos do TITAN."
                )

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        if consent:
            self.memory.append_message(
                conv_id=conv_id,
                role="assistant",
                content=reply,
                intent=intent,
                tools=tools_used,
                sources=sources,
                latency_ms=latency_ms,
                context_update=context_update,
            )
        self.self_improvement.record_latency("/api/ultron/chat", intent, provider_used, latency_ms, ok=True)

        return {
            "ok": True,
            "conversation_id": conv_id,
            "reply": reply,
            "intent": intent,
            "wake_word_detected": wake_triggered,
            "voice_origin": voice_origin,
            "action": action,
            "tools_used": tools_used,
            "sources": sources,
            "context_entities": context_update.get("entities", last_entities),
            "provider": provider_used,
            "fallback_used": fallback_used,
            "provider_error": provider_error,
            "latency_ms": latency_ms,
            "locks": ULTRON_LOCKS,
        }

    def stream_chat(
        self,
        *,
        message: str,
        conversation_id: str | None = None,
        hub: Any = None,
        symbol: str = "BTCUSDT.OTC",
        interval: str = "1m",
        voice_origin: bool = False,
        shadow_engine: Any = None,
    ) -> Generator[str, None, None]:
        """Gerador SSE real para exibição progressiva e rápida no frontend."""
        yield f"event: status\ndata: {json.dumps({'state': 'processing'}, ensure_ascii=False)}\n\n"
        result = self.chat(
            message=message,
            conversation_id=conversation_id,
            hub=hub,
            symbol=symbol,
            interval=interval,
            voice_origin=voice_origin,
            shadow_engine=shadow_engine,
        )
        words = result["reply"].split(" ")
        chunk_size = 6
        for i in range(0, len(words), chunk_size):
            piece = " ".join(words[i : i + chunk_size])
            if i + chunk_size < len(words):
                piece += " "
            yield f"event: token\ndata: {json.dumps({'text': piece}, ensure_ascii=False)}\n\n"
        yield f"event: done\ndata: {json.dumps(result, ensure_ascii=False)}\n\n"

    def status(self, hub: Any = None, symbol: str = "BTCUSDT.OTC", interval: str = "1m") -> dict[str, Any]:
        return {
            "ok": True,
            "identity": {
                "name": "ULTRON AI",
                "language": "pt-BR",
                "voice_preset": "Jarvis (pt-BR calmo)",
                "integrated_into": "TITAN VISION AI",
            },
            "models_and_providers": self.llm.active_config(),
            "free_tools": [
                "Open-Meteo (clima e previsão gratuita)",
                "Wikipedia PT REST API (conhecimento geral gratuito)",
                "DuckDuckGo Instant Answer (busca rápida gratuita)",
                "Google News RSS pt-BR (manchetes gratuitas)",
                "Web Speech API pt-BR (STT + wake word local no navegador)",
                "SpeechSynthesis pt-BR (TTS perfil Jarvis calmo no navegador)",
                "ULTRON VISION / LIVE VISION (decodificador PNG puro + NumPy)",
                "Pesquisa de Modelos (shortlist curada + descarte persistente + calibração + regimes + feedback loop)",
            ],
            "memory": self.memory.stats(),
            "preferences": self.memory.get_preferences(),
            "self_improvement": self.self_improvement.summary(),
            "model_research": self.research.get_overview(hub=hub, symbol=symbol, interval=interval),
            "browser_limitations": BROWSER_LIMITATIONS,
            "cost": {"monthly_usd": 0, "monthly_brl": 0, "paid_mandatory_dependency": False},
            "locks": ULTRON_LOCKS,
        }
