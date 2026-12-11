import os
import tempfile
from pathlib import Path

import pytest

os.environ["TITAN_CONNECT"] = "0"
os.environ["TITAN_DATA_DIR"] = tempfile.mkdtemp(prefix="titan-test-")
os.environ["APP_PASSWORD"] = "titan-test-secret"
Path(os.environ["TITAN_DATA_DIR"]).mkdir(parents=True, exist_ok=True)


@pytest.fixture(autouse=True)
def _reset_password_lockouts():
    from app.http_auth import reset_lockouts

    reset_lockouts()
    yield
    reset_lockouts()
