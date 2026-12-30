"""Assessores gratuitos. Sem OpenAI, Anthropic ou xAI. Peso inicial zero."""

from __future__ import annotations

import json
import os
import re

from .protocol import PROTOCOL

_SECRET_RE = re.compile(r"(key|token|authorization)[=:]\s*\S+", re.I)


def redact(text: str) -> str:
    if not text:
        return ""
    cleaned = _SECRET_RE.sub(r"\1=***", text)
    for env_name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        secret = os.environ.get(env_name)
        if secret and len(secret) > 6:
            cleaned = cleaned.replace(secret, "***")
    return cleaned


def llm_status() -> dict:
    ollama = os.environ.get("OLLAMA_ENABLED", "0") == "1"
    gemini = bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))
    return {
        "ollama_enabled": ollama,
        "ollama_model": os.environ.get("OLLAMA_MODEL", "qwen2.5:0.5b"),
        "gemini_free_enabled": gemini,
        "gemini_model": os.environ.get("GEMINI_MODEL", "gemini-2.0-flash"),
        "weight": float(PROTOCOL["llm_initial_weight"]),
        "paid_providers": [],
        "note": "Peso zero até prova em teste forward. LLMs não entram no backtest histórico.",
    }


def build_prompt(snapshot: dict) -> str:
    """Só o que já estava fechado na hora da decisão."""
    safe = {
        "symbol": snapshot.get("symbol"),
        "interval": snapshot.get("interval"),
        "decided_at_ms": snapshot.get("decided_at_ms"),
        "closed_candles": snapshot.get("closed_candles"),
        "indicators": snapshot.get("indicators"),
        "committee": snapshot.get("committee"),
        "context_labels": snapshot.get("context_labels"),
    }
    return (
        "Você é um assessor. Responda apenas JSON com as chaves "
        'direction (COMPRA, VENDA ou AGUARDAR), probability (0 a 1, probabilidade de alta) '
        "e rationale (uma frase). Use somente o JSON a seguir, que contém apenas dados já fechados. "
        "Não invente preço futuro.\n"
        + json.dumps(safe, ensure_ascii=False)
    )


def parse_advisor_json(raw: str) -> dict:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        start = raw.find("{")
        end = raw.rfind("}")
        if start < 0 or end <= start:
            return {"direction": "AGUARDAR", "probability": 0.5, "rationale": "resposta inválida — abstenção", "ok": False}
        try:
            data = json.loads(raw[start : end + 1])
        except json.JSONDecodeError:
            return {"direction": "AGUARDAR", "probability": 0.5, "rationale": "resposta inválida — abstenção", "ok": False}
    direction = str(data.get("direction") or "AGUARDAR").upper()
    if direction not in ("COMPRA", "VENDA", "AGUARDAR"):
        direction = "AGUARDAR"
    try:
        probability = float(data.get("probability"))
    except (TypeError, ValueError):
        probability = 0.5
    probability = min(1.0, max(0.0, probability))
    rationale = redact(str(data.get("rationale") or ""))[:400]
    return {"direction": direction, "probability": probability, "rationale": rationale, "ok": True}


class AdvisorGate:
    """Limites duros para não sair do gratuito. Sem teto de gasto porque não há cobrança."""

    def __init__(self):
        self.ollama_minute = {}
        self.gemini_day = {}
        self.gemini_blocked_until = 0

    def allow_ollama(self, minute_key: str) -> bool:
        used = self.ollama_minute.get(minute_key, 0)
        if used >= 4:
            return False
        self.ollama_minute[minute_key] = used + 1
        return True

    def allow_gemini(self, day_key: str, now_ms: int) -> bool:
        if now_ms < self.gemini_blocked_until:
            return False
        used = self.gemini_day.get(day_key, 0)
        if used >= 8:
            return False
        self.gemini_day[day_key] = used + 1
        return True

    def trip_gemini(self, now_ms: int) -> None:
        self.gemini_blocked_until = now_ms + 86_400_000


async def ask_ollama(prompt: str, gate: AdvisorGate, minute_key: str) -> dict:
    if os.environ.get("OLLAMA_ENABLED", "0") != "1":
        return {"member": "ollama", "direction": "AGUARDAR", "probability": 0.5, "rationale": "Ollama desligado", "weight": 0.0, "ok": False}
    if not gate.allow_ollama(minute_key):
        return {"member": "ollama", "direction": "AGUARDAR", "probability": 0.5, "rationale": "limite local de 4 chamadas por minuto", "weight": 0.0, "ok": False}
    from .collection_gate import SourceCategory, create_async_http_client

    model = os.environ.get("OLLAMA_MODEL", "qwen2.5:0.5b")
    try:
        async with create_async_http_client(
            category=SourceCategory.EXTERNAL_AUXILIARY,
            source="ollama_advisor",
            caller="llm_advisors.ask_ollama",
            url="http://127.0.0.1:11434/api/chat",
            timeout=20,
        ) as client:
            response = await client.post(
                "http://127.0.0.1:11434/api/chat",
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": prompt}],
                    "format": "json",
                    "stream": False,
                },
            )
            response.raise_for_status()
            content = response.json().get("message", {}).get("content", "")
    except Exception as exc:
        return {"member": "ollama", "direction": "AGUARDAR", "probability": 0.5, "rationale": f"Ollama indisponível ({type(exc).__name__})", "weight": 0.0, "ok": False}
    parsed = parse_advisor_json(content)
    parsed.update({"member": "ollama", "weight": 0.0, "model": model})
    return parsed


async def ask_gemini_free(prompt: str, gate: AdvisorGate, day_key: str, now_ms: int) -> dict:
    key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not key:
        return {"member": "gemini_free", "direction": "AGUARDAR", "probability": 0.5, "rationale": "sem chave gratuita — desligado", "weight": 0.0, "ok": False}
    if not gate.allow_gemini(day_key, now_ms):
        return {"member": "gemini_free", "direction": "AGUARDAR", "probability": 0.5, "rationale": "limite diário gratuito atingido", "weight": 0.0, "ok": False}
    from .collection_gate import SourceCategory, create_async_http_client

    model = os.environ.get("GEMINI_MODEL", "gemini-2.0-flash")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    try:
        async with create_async_http_client(
            category=SourceCategory.EXTERNAL_AUXILIARY,
            source="gemini_advisor",
            caller="llm_advisors.ask_gemini_free",
            url=url,
            timeout=20,
        ) as client:
            response = await client.post(
                url,
                headers={"x-goog-api-key": key, "Content-Type": "application/json"},
                json={"contents": [{"parts": [{"text": prompt}]}]},
            )
        if response.status_code in (401, 403, 429) or "billing" in response.text.lower():
            gate.trip_gemini(now_ms)
            return {"member": "gemini_free", "direction": "AGUARDAR", "probability": 0.5, "rationale": f"cota ou recusa HTTP {response.status_code} — abstenção", "weight": 0.0, "ok": False}
        response.raise_for_status()
        parts = response.json()["candidates"][0]["content"]["parts"]
        content = parts[0].get("text", "")
    except Exception as exc:
        return {"member": "gemini_free", "direction": "AGUARDAR", "probability": 0.5, "rationale": f"falha na API gratuita ({type(exc).__name__})", "weight": 0.0, "ok": False}
    parsed = parse_advisor_json(content)
    parsed.update({"member": "gemini_free", "weight": 0.0})
    return parsed
