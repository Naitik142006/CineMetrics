"""
CineMetrics — Pytest Configuration & Test Fixtures
Isolates unit/integration tests from the live network in test_sync while keeping
full FastAPI TestClient coverage against an isolated temporary SQLite copy of the DB
so running pytest NEVER mutates the real cinemetrics.db!
"""

import os
import shutil
import sys
import tempfile
from pathlib import Path

root_dir = Path(__file__).resolve().parent.parent
if str(root_dir) not in sys.path:
    sys.path.insert(0, str(root_dir))

# Isolate database into a temporary copy before importing backend app/session!
_src_db = root_dir / "cinemetrics.db"
_tmp_dir = Path(tempfile.mkdtemp(prefix="cinemetrics_pytest_"))
_tmp_db = _tmp_dir / "test_cinemetrics.db"
if _src_db.exists():
    shutil.copy2(_src_db, _tmp_db)
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp_db.as_posix()}"

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.db.init_db import init_db


@pytest.fixture(scope="session", autouse=True)
def setup_test_database():
    """Ensures isolated test database tables exist before execution, cleans up after."""
    init_db(force_reseed=False)
    yield
    try:
        from backend.app.db.session import engine
        engine.dispose()
    except Exception:
        pass
    shutil.rmtree(_tmp_dir, ignore_errors=True)


@pytest.fixture(scope="module")
def client():
    """Provides reusable TestClient instance for API integration testing."""
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def auth_headers(client):
    """Registers a temporary test user in the isolated DB and returns Bearer headers."""
    import uuid
    email = f"pytest_runner_{uuid.uuid4().hex[:8]}@cinemetrics.test"
    resp = client.post(
        "/api/v1/auth/register",
        json={"name": "Pytest Runner", "email": email, "password": "TestRunnerPassword!123"},
    )
    assert resp.status_code == 201
    token = resp.json()["token"]
    return {"Authorization": f"Bearer {token}"}
