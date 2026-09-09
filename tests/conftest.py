"""
PulseWatch AI - Pytest fixtures
==================================
Every test runs against an isolated temporary SQLite database and the
background scheduler is NOT started (tests call monitoring code
directly / through the API, not through the real-time loop), so tests
never depend on external websites or timing.
"""
from __future__ import annotations

import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Point at a throwaway SQLite file BEFORE importing anything that reads
# config/database at import time.
_tmp_dir = tempfile.mkdtemp(prefix="pulsewatch_test_")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp_dir}/test.db"
os.environ["ALLOW_PRIVATE_MONITORING"] = "true"  # tests use mocked/local targets
os.environ["PULSEWATCH_DISABLE_SCHEDULER"] = "true"  # tests drive checks explicitly, not the background loop
os.environ.setdefault("OPENAI_API_KEY", "")
os.environ.setdefault("ANTHROPIC_API_KEY", "")
os.environ.setdefault("GEMINI_API_KEY", "")

from fastapi.testclient import TestClient  # noqa: E402

from database import Base, engine, SessionLocal  # noqa: E402
import models  # noqa: E402,F401


@pytest.fixture(scope="function", autouse=True)
def clean_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def db_session():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def client():
    from app import app
    with TestClient(app) as c:
        yield c
