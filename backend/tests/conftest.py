"""Pytest fixtures backed by a throwaway portable PostgreSQL instance.

Environment variables must be set before importing application modules because
core.config reads them at import time. The database schema is rebuilt once per
session and business tables are truncated between tests.
"""
import os
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

os.environ.setdefault(
    "DATABASE_URL",
    os.environ.get("TEST_DATABASE_URL", "postgresql://wangxu@/wangxu?host=/tmp&port=18155"),
)
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("PROJECT_ID", "wangxu-test")
os.environ.setdefault("JWT_SECRET", "test-secret-with-at-least-32-characters-long")
os.environ.setdefault("SEED_DEMO", "false")

import psycopg  # noqa: E402
from psycopg.rows import dict_row  # noqa: E402

from core.bootstrap import migrate  # noqa: E402
from core.passwords import encode_password  # noqa: E402

PROTECTED_TABLES = {"schema_migrations", "audit_events", "jobs"}


@pytest.fixture(scope="session", autouse=True)
def _database():
    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as admin:
        admin.execute("DROP SCHEMA public CASCADE")
        admin.execute("CREATE SCHEMA public")
    migrate()
    yield


@pytest.fixture()
def conn():
    connection = psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row, autocommit=True)
    try:
        yield connection
    finally:
        connection.close()


@pytest.fixture()
def clean(conn):
    rows = conn.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'").fetchall()
    tables = [row["tablename"] for row in rows if row["tablename"] not in PROTECTED_TABLES]
    conn.execute("TRUNCATE " + ", ".join(tables) + " RESTART IDENTITY CASCADE")
    yield conn


@pytest.fixture()
def users(clean):
    for username, role in (("admin", "admin"), ("operator", "operator"), ("viewer", "viewer")):
        clean.execute(
            "INSERT INTO users(username,password,role) VALUES (%s,%s,%s)",
            (username, encode_password(f"{username}-pw"), role),
        )
    yield clean


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient

    from main import app

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def auth(client):
    def login(role):
        response = client.post("/auth/login", json={"username": role, "password": f"{role}-pw"})
        assert response.status_code == 200, response.text
        token = response.json()["access_token"]
        return {"Authorization": f"Bearer {token}"}

    return login
