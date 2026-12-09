"""Shared test helpers: a tiny in-memory stand-in for MongoDB (no server needed)."""
import os
import re
import sys

import pytest

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

# Tests of the old Factor 1 method run with cutoff v2 switched off;
# tests/test_cutoff_v2_integration.py switches it on itself.
os.environ["ASCENT_CUTOFF_V2"] = "0"

# Never use a real secret in tests.
os.environ.pop("ASCENT_SECRET_KEY", None)
os.environ.pop("ASCENT_ALLOW_QUERY_TOKEN", None)


class FakeCursor:
    def __init__(self, docs):
        self.docs = docs

    async def to_list(self, length=None):
        return self.docs if length is None else self.docs[:length]


class FakeCol:
    """Supports equality, $regex and projection {field: 0 or 1}."""

    def __init__(self, docs=None):
        self.docs = [dict(d) for d in (docs or [])]

    @staticmethod
    def _match(doc, query):
        for key, want in query.items():
            if isinstance(want, dict) and "$regex" in want:
                flags = re.I if "i" in want.get("$options", "") else 0
                if not re.search(want["$regex"], str(doc.get(key, "")), flags):
                    return False
            elif doc.get(key) != want:
                return False
        return True

    @staticmethod
    def _project(doc, proj):
        out = dict(doc)
        if proj:
            if any(v == 1 for v in proj.values()):
                out = {k: v for k, v in out.items()
                       if proj.get(k) == 1}
            for k, v in proj.items():
                if v == 0:
                    out.pop(k, None)
        return out

    def find(self, query=None, proj=None):
        rows = [self._project(d, proj) for d in self.docs
                if self._match(d, query or {})]
        return FakeCursor(rows)

    async def find_one(self, query=None, proj=None, sort=None):
        rows = [d for d in self.docs if self._match(d, query or {})]
        if sort:
            key, direction = sort[0]
            rows.sort(key=lambda d: d.get(key, 0), reverse=direction < 0)
        return self._project(rows[0], proj) if rows else None

    async def insert_one(self, doc):
        self.docs.append(dict(doc))
        return type("R", (), {"inserted_id": len(self.docs)})

    async def update_one(self, query, update):
        for d in self.docs:
            if self._match(d, query):
                d.update(update.get("$set", {}))
                return

    async def estimated_document_count(self):
        return len(self.docs)


class FakeDB(dict):
    """db['name'] -> FakeCol, created on first use."""

    def __missing__(self, name):
        self[name] = FakeCol()
        return self[name]


@pytest.fixture
def fake_db(monkeypatch):
    import app.database as database
    db = FakeDB()
    monkeypatch.setattr(database, "db", db)
    return db


@pytest.fixture
def client(fake_db):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.routes import auth as auth_routes
    # login throttle is in memory: start every test clean
    for name in ("_failed_logins",):
        store = getattr(auth_routes, name, None)
        if isinstance(store, dict):
            store.clear()
    return TestClient(app, raise_server_exceptions=False)
