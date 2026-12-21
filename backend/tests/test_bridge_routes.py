"""A ponte legada do Tampermonkey não deve ser publicada pela aplicação."""
from fastapi.testclient import TestClient

from app.main import build_app
from app.store import Store


def test_legacy_bridge_routes_are_not_exposed(tmp_path):
    app = build_app(Store(tmp_path / "bridge-disabled.db"))
    with TestClient(app) as client:
        paths = client.get("/openapi.json").json()["paths"]
    assert not any(path.startswith("/api/bridge") for path in paths)
