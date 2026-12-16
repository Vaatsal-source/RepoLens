from fastapi.testclient import TestClient

from core import config
from pipeline import jobs
import main
from storage.models import IngestionJob


def client():
    return TestClient(main.app)  # no `with`: skips lifespan, tables come from the fixture


def signup(c, email="ann@example.com", name="Ann"):
    r = c.post("/api/auth/signup", json={"email": email, "password": "correct horse", "display_name": name})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_signup_login_me_roundtrip():
    c = client()
    headers = signup(c)
    assert c.get("/api/me", headers=headers).json()["email"] == "ann@example.com"
    assert c.post("/api/auth/login", json={"email": "ann@example.com", "password": "correct horse"}).status_code == 200
    bad = c.post("/api/auth/login", json={"email": "ann@example.com", "password": "wrong"})
    unknown = c.post("/api/auth/login", json={"email": "nobody@example.com", "password": "wrong"})
    assert bad.status_code == unknown.status_code == 401 and bad.json() == unknown.json()  # no user enumeration


def test_duplicate_email_and_weak_password_are_rejected():
    c = client()
    signup(c)
    assert c.post("/api/auth/signup", json={"email": "ANN@example.com", "password": "correct horse", "display_name": "x"}).status_code == 409
    assert c.post("/api/auth/signup", json={"email": "b@example.com", "password": "short", "display_name": "x"}).status_code == 400


def test_protected_routes_require_a_valid_token():
    c = client()
    for method, path in [("get", "/api/repos"), ("post", "/api/ingest"), ("post", "/api/search/stream")]:
        assert getattr(c, method)(path).status_code in (401, 422)
    assert c.get("/api/repos", headers={"Authorization": "Bearer garbage"}).status_code == 401


def test_ingest_validates_input_and_queues_a_job():
    c = client()
    h = signup(c)
    for body in [
        {"repository_url": "file:///etc/passwd", "repository_id": "ok-name"},
        {"repository_url": "https://github.com/a/b", "repository_id": "../../etc"},
        {"repository_url": "https://evil.example/a/b", "repository_id": "ok-name"},
    ]:
        assert c.post("/api/ingest", json=body, headers=h).status_code == 400
    r = c.post("/api/ingest", json={"repository_url": "https://github.com/octocat/Spoon-Knife", "repository_id": "Spoon"}, headers=h)
    assert r.status_code == 202 and r.json()["job"]["status"] == "queued"
    job_id = r.json()["job"]["id"]
    assert c.get(f"/api/ingest/jobs/{job_id}", headers=h).json()["repository_id"] == "spoon"
    # same workspace again while pending -> 409
    again = c.post("/api/ingest", json={"repository_url": "https://github.com/octocat/Spoon-Knife", "repository_id": "spoon"}, headers=h)
    assert again.status_code == 409


def test_users_cannot_see_or_query_each_others_workspaces():
    c = client()
    ann, bob = signup(c, "ann@example.com"), signup(c, "bob@example.com", "Bob")
    r = c.post("/api/ingest", json={"repository_url": "https://github.com/a/b", "repository_id": "private"}, headers=ann)
    job_id = r.json()["job"]["id"]
    assert c.get("/api/repos", headers=bob).json() == []
    assert c.get(f"/api/ingest/jobs/{job_id}", headers=bob).status_code == 404
    assert c.post("/api/search", json={"query": "hi", "repository_id": "private"}, headers=bob).status_code == 404
    assert c.delete("/api/repos/private", headers=bob).status_code == 404
    assert [x["id"] for x in c.get("/api/repos", headers=ann).json()] == ["private"]


def test_ingest_rate_limit_returns_429_with_retry_after(monkeypatch):
    monkeypatch.setattr(config, "RL_INGEST", (2, 3600))
    monkeypatch.setattr(config, "MAX_PENDING_JOBS_PER_USER", 99)
    c = client()
    h = signup(c)
    codes = [c.post("/api/ingest", json={"repository_url": f"https://github.com/a/r{i}", "repository_id": f"repo-{i}"}, headers=h) for i in range(3)]
    assert [r.status_code for r in codes] == [202, 202, 429]
    assert int(codes[2].headers["Retry-After"]) > 0 and "limit" in codes[2].json()["detail"]


def test_invalid_input_does_not_consume_rate_limit(monkeypatch):
    monkeypatch.setattr(config, "RL_INGEST", (1, 3600))
    c = client()
    h = signup(c)
    for _ in range(3):
        assert c.post("/api/ingest", json={"repository_url": "nope", "repository_id": "x"}, headers=h).status_code == 400
    assert c.post("/api/ingest", json={"repository_url": "https://github.com/a/b", "repository_id": "fine"}, headers=h).status_code == 202


def test_auth_endpoints_are_rate_limited_per_ip(monkeypatch):
    monkeypatch.setattr(config, "RL_AUTH", (3, 600))
    c = client()
    codes = [c.post("/api/auth/login", json={"email": "x@y.co", "password": "whatever1"}).status_code for _ in range(5)]
    assert codes == [401, 401, 401, 429, 429]


def test_pending_job_cap_per_user(monkeypatch):
    monkeypatch.setattr(config, "RL_INGEST", (99, 3600))
    c = client()
    h = signup(c)
    codes = [c.post("/api/ingest", json={"repository_url": f"https://github.com/a/r{i}", "repository_id": f"repo-{i}"}, headers=h).status_code for i in range(4)]
    assert codes == [202, 202, 429, 429]
