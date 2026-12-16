"""Test harness: SQLite instead of Neon, in-memory fakes for Pinecone/Neo4j, and the local AI proxy
instead of Gemini, so the whole suite runs offline and spends zero API quota."""
import math
import os
import socket
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


_db = Path(tempfile.gettempdir()) / "repolens_test.db"
if _db.exists():
    _db.unlink()
PROXY_PORT = _free_port()
os.environ.update({
    "DATABASE_URL": f"sqlite:///{_db.as_posix()}",
    "GEMINI_API_KEY": "test-key",
    "GEMINI_BASE_URL": f"http://127.0.0.1:{PROXY_PORT}",
    "JWT_SECRET": "test-secret",
    "WORKER_ENABLED": "0",
    "RL_AUTH_LIMIT": "1000",
})

import httpx  # noqa: E402
import pytest  # noqa: E402

from devtools import ai_proxy  # noqa: E402

_server, _thread, _app = ai_proxy.run_in_thread(PROXY_PORT)

from core import services  # noqa: E402
from storage.models import Base  # noqa: E402
from storage.postgres_client import engine  # noqa: E402


class FakeVector:
    def __init__(self):
        self.ns = {}

    def init_collection(self, vector_size=768, force_recreate=False):
        pass

    def make_point_id(self, repo, path, start_line=0):
        return f"{repo}::{path}::{start_line}"

    def delete_repository_vectors(self, repo):
        self.ns.pop(repo, None)

    def upsert_many(self, repo, items, batch_size=100):
        self.ns.setdefault(repo, {}).update({i["id"]: i for i in items})

    def search(self, vector, repo, limit=20):
        out = []
        for item in self.ns.get(repo, {}).values():
            score = sum(a * b for a, b in zip(vector, item["values"]))
            m = item["metadata"]
            out.append({"score": score, "file_path": m["file_path"], "start_line": m["start_line"], "end_line": m["end_line"],
                        "symbols": m["symbols"], "snippet": m["text"]})
        return sorted(out, key=lambda r: r["score"], reverse=True)[:limit]


class FakeGraph:
    def __init__(self):
        self.repos = {}

    def replace_repository(self, repo, paths, edges):
        self.repos[repo] = {"paths": set(paths), "edges": edges}

    def delete_repository(self, repo):
        self.repos.pop(repo, None)

    def neighbors(self, repo, paths, limit=8):
        data = self.repos.get(repo, {"paths": set(), "edges": []})
        return {p: {"imports": [e["dst"] for e in data["edges"] if e["src"] == p],
                    "imported_by": [e["src"] for e in data["edges"] if e["dst"] == p]} for p in paths}

    def close(self):
        pass


@pytest.fixture(autouse=True)
def fresh_state():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    services.reset()
    services.override("vector", FakeVector())
    services.override("graph", FakeGraph())
    from ai import search_engine
    from ai import agent_engine
    search_engine._QUERY_VECTOR_CACHE.clear()
    agent_engine._ANSWER_CACHE.clear()
    httpx.post(f"http://127.0.0.1:{PROXY_PORT}/__reset")
    yield


@pytest.fixture
def proxy():
    base = f"http://127.0.0.1:{PROXY_PORT}"

    class Handle:
        def configure(self, **kw):
            httpx.post(f"{base}/__config", json=kw)

        def stats(self):
            return httpx.get(f"{base}/__stats").json()

        def requests(self, kind):
            return self.stats()["by_kind"].get(kind, {}).get("requests", 0)

    return Handle()


@pytest.fixture
def no_sleep():
    return lambda seconds: None


SAMPLE_REPO = [
    {"relative_path": "README.md", "extension": ".md", "content": "# Demo shop\nA small shop with carts and payments.\n"},
    {"relative_path": "shop/cart.py", "extension": ".py",
     "content": "from shop.pricing import total\n\nclass Cart:\n    def add_item(self, item):\n        self.items.append(item)\n\n    def checkout(self):\n        return total(self.items)\n"},
    {"relative_path": "shop/pricing.py", "extension": ".py",
     "content": "def total(items):\n    return sum(i.price for i in items)\n\ndef apply_discount(amount, pct):\n    return amount * (1 - pct)\n"},
    {"relative_path": "shop/auth.py", "extension": ".py",
     "content": "def login(user, password):\n    # verifies the password hash and returns a session token\n    return verify(user, password)\n"},
]
