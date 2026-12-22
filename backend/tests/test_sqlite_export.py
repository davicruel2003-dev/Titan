import base64
import sqlite3

from fastapi.testclient import TestClient

from app.main import build_app
from app.store import Store

PASSWORD = "sqlite-export-test-secret"


def _auth():
    token = base64.b64encode(f"owner:{PASSWORD}".encode()).decode("ascii")
    return {"Authorization": f"Basic {token}"}


def test_sqlite_export_requires_password(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    store = Store(tmp_path / "operational.db")
    store.audit("export-proof", {"id": 731})
    app = build_app(store)
    with TestClient(app) as client:
        response = client.get("/api/diagnostics/sqlite-export")
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == 'Basic realm="TITAN"'
    store.close()


def test_sqlite_export_returns_consistent_database_and_no_store_headers(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    store = Store(tmp_path / "operational.db")
    store.audit("export-proof", {"id": 731})
    app = build_app(store)
    try:
        with TestClient(app) as client:
            response = client.get("/api/diagnostics/sqlite-export", headers=_auth())
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("application/vnd.sqlite3")
            assert "attachment" in response.headers["content-disposition"]
            assert response.headers["cache-control"] == "no-store, private"
            assert response.headers["x-content-type-options"] == "nosniff"
            assert response.content.startswith(b"SQLite format 3\x00")

            export_path = tmp_path / "received.sqlite3"
            export_path.write_bytes(response.content)
            with sqlite3.connect(export_path) as conn:
                assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                row = conn.execute(
                    "SELECT kind, payload_json FROM audit WHERE kind='export-proof'"
                ).fetchone()
            assert row is not None
            assert '"id": 731' in row[1]
    finally:
        store.close()


def test_sqlite_export_is_a_snapshot_not_a_live_database(tmp_path):
    from app.sqlite_export import create_sqlite_export

    store = Store(tmp_path / "operational.db")
    try:
        store.audit("before-export", {"value": 1})
        snapshot = create_sqlite_export(store)
        try:
            store.audit("after-export", {"value": 2})
            with sqlite3.connect(snapshot) as conn:
                kinds = [row[0] for row in conn.execute("SELECT kind FROM audit ORDER BY id")]
            assert kinds == ["before-export"]
        finally:
            snapshot.unlink(missing_ok=True)
    finally:
        store.close()
