"""Ponte privada /api/bridge/*: autenticacao obrigatoria, somente leitura, rejeicao de payloads perigosos."""

import base64
import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import bridge_routes
from app.bridge_routes import DEFAULT_PROFILE, STATE, canonical_json, profile_sha256
from app.main import build_app
from app.store import Store

PASSWORD = "titan-test-secret"  # mesma senha ficticia do conftest


def _basic(password: str = PASSWORD) -> dict[str, str]:
    token = base64.b64encode(f"titan:{password}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    STATE.reset()
    # Cada teste usa seu próprio arquivo para não compartilhar estado SQLite.
    store = Store(tmp_path / "bridge-routes.sqlite3")
    app = build_app(store)
    try:
        with TestClient(app) as c:
            yield c
    finally:
        store.close()
        STATE.reset()


ROUTES = [
    ("GET", "/api/bridge/status"),
    ("GET", "/api/bridge/profile"),
    ("POST", "/api/bridge/profile"),
    ("POST", "/api/bridge/profile/rollback"),
    ("GET", "/api/bridge/command"),
    ("POST", "/api/bridge/command"),
    ("POST", "/api/bridge/heartbeat"),
]


@pytest.mark.parametrize("method,path", ROUTES)
def test_unauthenticated_is_401(client, method, path):
    r = client.request(method, path, json={"command": "AGUARDAR"})
    assert r.status_code == 401
    assert r.headers["www-authenticate"] == 'Basic realm="TITAN"'


@pytest.mark.parametrize("method,path", ROUTES)
def test_wrong_password_is_401(client, method, path):
    r = client.request(method, path, json={"command": "AGUARDAR"}, headers=_basic("errada"))
    assert r.status_code == 401


def test_no_password_configured_is_503(client, monkeypatch):
    monkeypatch.delenv("APP_PASSWORD", raising=False)
    assert client.get("/api/bridge/status", headers=_basic()).status_code == 503


def test_no_wildcard_cors(client):
    r = client.get("/api/bridge/profile", headers={**_basic(), "Origin": "https://app.xglobalbroker.com"})
    assert r.status_code == 200
    assert "access-control-allow-origin" not in {k.lower() for k in r.headers}
    pre = client.options("/api/bridge/profile", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})
    assert pre.headers.get("access-control-allow-origin") != "*"


def test_status_authenticated(client):
    r = client.get("/api/bridge/status", headers=_basic())
    assert r.status_code == 200
    body = r.json()
    assert body["mode"] == "READ_ONLY"
    assert body["real_orders"] == 0
    assert body["live_execution"] is False
    assert body["martingale_cap"] == 1.0
    assert body["active_profile_version"] == 1
    assert body["active_command"] == "AGUARDAR"
    assert body["last_heartbeat"] is None


def test_default_profile_matches_gb51_and_canonical_hash(client):
    r = client.get("/api/bridge/profile", headers=_basic())
    assert r.status_code == 200
    env = r.json()
    assert env["profile"] == DEFAULT_PROFILE
    assert env["version"] == 1
    digest = hashlib.sha256(canonical_json(env["profile"]).encode("utf-8")).hexdigest()
    assert env["sha256"] == digest
    assert env["sha256"] == "f741060ba0a9b2eb03e1fee4d8a30c28ba18aac16daf48b4d8eb583e0d863d69"
    assert env["real_orders"] == 0
    assert "martingale_cap" not in env


def _v2():
    p = json.loads(json.dumps(DEFAULT_PROFILE))
    p["version"] = 2
    p["targets"]["balance"]["selectors"].insert(0, "[data-xg='wallet-total']")
    return p


def test_post_profile_updates_and_keeps_previous(client):
    v2 = _v2()
    r = client.post("/api/bridge/profile", json=v2, headers=_basic())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["version"] == 2
    assert body["sha256"] == profile_sha256(v2)
    assert body["previous_version"] == 1
    got = client.get("/api/bridge/profile", headers=_basic()).json()
    assert got["profile"] == v2
    rb = client.post("/api/bridge/profile/rollback", headers=_basic())
    assert rb.status_code == 200
    assert rb.json()["version"] == 1
    assert client.get("/api/bridge/profile", headers=_basic()).json()["sha256"] == profile_sha256(DEFAULT_PROFILE)


def test_post_profile_envelope_with_sha(client):
    v2 = _v2()
    env = {"profile": v2, "version": 2, "sha256": profile_sha256(v2)}
    assert client.post("/api/bridge/profile", json=env, headers=_basic()).status_code == 200
    bad = {"profile": v2, "version": 2, "sha256": "0" * 64}
    assert client.post("/api/bridge/profile", json=bad, headers=_basic()).status_code == 400


MALICIOUS_PROFILES = [
    ("live_execution", lambda p: p.update({"live_execution": True}), 403),
    ("real_orders", lambda p: p.update({"real_orders": 1}), 403),
    ("auto_click", lambda p: p.update({"auto_click": True}), 403),
    ("martingale", lambda p: p.update({"martingale": 2.0}), 403),
    ("nested_live", lambda p: p["targets"]["buy_button"].update({"live": True}), 403),
    ("script", lambda p: p["targets"]["symbol"]["selectors"].append("<script>alert(1)<\\/script>"), 403),
    ("eval", lambda p: p["targets"]["symbol"]["selectors"].append("eval(1)"), 403),
    ("handler", lambda p: p["targets"]["payout"]["selectors"].append("[onclick=x]"), 403),
    ("js_url", lambda p: p["targets"]["payout"]["selectors"].append("javascript:1"), 403),
    ("function_ctor", lambda p: p["targets"]["payout"]["text_patterns"].append("Function(1)"), 403),
    ("extra_top", lambda p: p.update({"extra": 1}), 400),
    ("unknown_target", lambda p: p["targets"].update({"stake_input": {"selectors": ["input"]}}), 400),
    ("bad_schema", lambda p: p.update({"schema": "other"}), 400),
    ("bad_version", lambda p: p.update({"version": "2"}), 400),
    ("bad_selector_chars", lambda p: p["targets"]["symbol"]["selectors"].append("div;{}"), 400),
]


@pytest.mark.parametrize("name,mutate,status", MALICIOUS_PROFILES, ids=[m[0] for m in MALICIOUS_PROFILES])
def test_malicious_profiles_rejected_and_state_unchanged(client, name, mutate, status):
    p = _v2()
    mutate(p)
    r = client.post("/api/bridge/profile", json=p, headers=_basic())
    assert r.status_code == status, (name, r.status_code, r.text)
    assert r.json()["real_orders"] == 0
    assert client.get("/api/bridge/profile", headers=_basic()).json()["version"] == 1


def test_profile_invalid_json_and_too_large(client):
    r = client.post("/api/bridge/profile", content=b"{nope", headers={**_basic(), "Content-Type": "application/json"})
    assert r.status_code == 400
    big = json.dumps({"x": "a" * 70000})
    r = client.post("/api/bridge/profile", content=big, headers={**_basic(), "Content-Type": "application/json"})
    assert r.status_code == 400


@pytest.mark.parametrize("cmd", ["AGUARDAR", "SIGNAL_PAPER_ONLY", "DESLIGAR", "aguardar"])
def test_command_allowed(client, cmd):
    r = client.post("/api/bridge/command", json={"command": cmd, "message": "teste"}, headers=_basic())
    assert r.status_code == 200, r.text
    got = client.get("/api/bridge/command", headers=_basic()).json()
    assert got["command"] == cmd.upper()
    assert got["message"] == "teste"
    assert isinstance(got["updated_at_ms"], int)
    assert got["real_orders"] == 0
    assert got["paper_only"] is True


@pytest.mark.parametrize("cmd", ["BUY", "SELL", "COMPRAR", "VENDER", "LIVE", "CALL", "PUT", ""])
def test_command_forbidden(client, cmd):
    client.post("/api/bridge/command", json={"command": "DESLIGAR"}, headers=_basic())
    r = client.post("/api/bridge/command", json={"command": cmd}, headers=_basic())
    assert r.status_code in (400, 403)
    if cmd:
        assert r.status_code == 403
    assert client.get("/api/bridge/command", headers=_basic()).json()["command"] == "DESLIGAR"


@pytest.mark.parametrize("payload", [
    {"command": "AGUARDAR", "live_execution": True},
    {"command": "AGUARDAR", "real_orders": 1},
    {"command": "AGUARDAR", "martingale": 2},
    {"command": "AGUARDAR", "auto_click": True},
    {"command": "AGUARDAR", "message": "<script>x<\\/script>"},
    {"command": "AGUARDAR", "direction": "BUY"},
])
def test_command_dangerous_payload_rejected(client, payload):
    r = client.post("/api/bridge/command", json=payload, headers=_basic())
    assert r.status_code in (400, 403), r.text
    assert client.get("/api/bridge/command", headers=_basic()).json()["command"] == "AGUARDAR"


def test_heartbeat_roundtrip(client):
    hb = {"state": "AGUARDAR", "profile_version": 1, "symbol": "BTCUSDT.OTC", "payout": 85, "balance_present": True, "client_ts_ms": 1797000000000}
    r = client.post("/api/bridge/heartbeat", json=hb, headers=_basic())
    assert r.status_code == 200, r.text
    assert r.json()["real_orders"] == 0
    st = client.get("/api/bridge/status", headers=_basic()).json()
    assert st["heartbeat_count"] == 1
    for k, v in hb.items():
        assert st["last_heartbeat"][k] == v
    assert isinstance(st["last_heartbeat"]["received_at_ms"], int)


@pytest.mark.parametrize("hb", [
    {"state": "COMPRANDO"},
    {"symbol": "<script>"},
    {"payout": 150},
    {"balance_present": "yes"},
    {"profile_version": -1},
    {"cookie": "abc"},
    {"live_execution": True},
    {"real_orders": 1},
    [],
])
def test_heartbeat_invalid_rejected(client, hb):
    r = client.post("/api/bridge/heartbeat", json=hb, headers=_basic())
    assert r.status_code in (400, 403), r.text
    assert client.get("/api/bridge/status", headers=_basic()).json()["heartbeat_count"] == 0


def test_existing_routes_still_protected(client):
    assert client.get("/healthz").status_code == 200
    assert client.get("/api/safety").status_code == 401
    assert client.get("/api/safety", headers=_basic()).status_code == 200


def test_protected_files_untouched():
    import subprocess

    root = Path(__file__).resolve().parents[2]
    changed = subprocess.run(["git", "diff", "--name-only", "HEAD"], cwd=root, capture_output=True, text=True).stdout.split()
    untracked = subprocess.run(["git", "ls-files", "--others", "--exclude-standard"], cwd=root, capture_output=True, text=True).stdout.split()
    allowed = {"backend/app/bridge_routes.py", "backend/app/main.py", "backend/tests/test_bridge_routes.py"}
    assert set(changed) | set(untracked) <= allowed, (changed, untracked)


def test_injected_store_never_starts_neon_snapshot_loop(tmp_path, monkeypatch):
    from app import main as main_module

    called = False

    async def unexpected_snapshot_loop(store):
        nonlocal called
        called = True

    monkeypatch.setattr(main_module, "snapshot_loop", unexpected_snapshot_loop)
    store = Store(tmp_path / "injected-store-no-neon.sqlite3")
    app = build_app(store)
    try:
        with TestClient(app):
            assert called is False
            assert app.state.persistence_task is None
    finally:
        store.close()
