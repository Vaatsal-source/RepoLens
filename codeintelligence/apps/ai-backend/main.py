from pathlib import Path

from dotenv import load_dotenv

# Load .env.local first (it wins), then .env, before any module reads its settings.
_here = Path(__file__).parent
load_dotenv(_here / ".env.local")
load_dotenv(_here / ".env")

from core import dns_fallback  # noqa: E402

dns_fallback.install()

import json  # noqa: E402
import os  # noqa: E402
from contextlib import asynccontextmanager  # noqa: E402
from datetime import datetime  # noqa: E402

from fastapi import Depends, FastAPI, HTTPException, Request  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import StreamingResponse  # noqa: E402
from pydantic import BaseModel  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402

from security import auth  # noqa: E402
from core import config  # noqa: E402
from pipeline import ingestion  # noqa: E402
from pipeline import jobs  # noqa: E402
from security import ratelimit  # noqa: E402
from core import services  # noqa: E402
from security import validation  # noqa: E402
from ai.agent_engine import CodeIntelAgenticPlatform  # noqa: E402
from storage.models import IngestionJob, Repository, User  # noqa: E402
from storage.postgres_client import PostgresClient, session_scope  # noqa: E402

_worker = None


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _worker
    if config.IS_PRODUCTION and not config.JWT_SECRET:
        raise RuntimeError("JWT_SECRET must be set in production.")
    PostgresClient().init_tables()
    if config.WORKER_ENABLED:
        _worker = jobs.Worker(ingestion.process_job)
        _worker.start()
    yield
    if _worker:
        _worker.stop()
    try:
        services.get("graph").close()
    except Exception:  # noqa: BLE001
        pass


app = FastAPI(title="RepoLens API", version="3.0.0", lifespan=lifespan)

allowed_origins = ["http://localhost:3000", "http://127.0.0.1:3000"]
for origin in os.getenv("PRODUCTION_FRONTEND_URL", "").split(","):
    origin = origin.strip().rstrip("/")
    if origin:
        allowed_origins.append(origin)

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=False,  # bearer tokens, not cookies
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Retry-After"],
)

platform = CodeIntelAgenticPlatform()


# ---------------------------------------------------------------- schemas
class SignupRequest(BaseModel):
    email: str
    password: str
    display_name: str


class LoginRequest(BaseModel):
    email: str
    password: str


class IngestRequest(BaseModel):
    repository_url: str
    repository_id: str


class SearchRequest(BaseModel):
    query: str
    repository_id: str


def _bad_request(exc: validation.ValidationError):
    raise HTTPException(status_code=400, detail=str(exc))


def _owned_ready_repo(user: User, slug: str) -> Repository:
    try:
        slug = validation.normalize_slug(slug)
    except validation.ValidationError as exc:
        _bad_request(exc)
    with session_scope() as session:
        repo = session.get(Repository, jobs.internal_repo_id(user.id, slug))
        if repo is None or repo.user_id != user.id:
            raise HTTPException(status_code=404, detail="That workspace doesn't exist in your library.")
        if repo.indexed_at is None:
            raise HTTPException(status_code=409, detail="This workspace is still being indexed. Wait for it to finish.")
        return repo


def _repo_dict(repo: Repository, latest_job: IngestionJob = None) -> dict:
    return {
        "id": repo.name, "url": repo.clone_url, "status": repo.status, "file_count": repo.file_count or 0,
        "indexed_at": repo.indexed_at.isoformat() if repo.indexed_at else None,
        "latest_job": jobs.job_to_dict(latest_job) if latest_job else None,
    }


# ---------------------------------------------------------------- health
@app.get("/api/health")
def health_check():
    return {"status": "healthy", "engine": "RepoLens"}


# ---------------------------------------------------------------- auth
@app.post("/api/auth/signup", status_code=201)
def signup(payload: SignupRequest, request: Request):
    ratelimit.enforce(f"auth:ip:{ratelimit.client_ip(request)}", *config.RL_AUTH, message="Too many sign-up attempts.")
    try:
        email = validation.normalize_email(payload.email)
        password = validation.validate_password(payload.password)
        name = validation.validate_display_name(payload.display_name)
    except validation.ValidationError as exc:
        _bad_request(exc)
    try:
        with session_scope() as session:
            user = User(email=email, password_hash=auth.hash_password(password), display_name=name, last_login_at=datetime.utcnow())
            session.add(user)
            session.flush()
            result = {"token": auth.create_token(user.id), "user": auth.public_user(user)}
    except IntegrityError:
        raise HTTPException(status_code=409, detail="An account with this email already exists. Try signing in.")
    return result


@app.post("/api/auth/login")
def login(payload: LoginRequest, request: Request):
    ratelimit.enforce(f"auth:ip:{ratelimit.client_ip(request)}", *config.RL_AUTH, message="Too many sign-in attempts.")
    try:
        email = validation.normalize_email(payload.email)
    except validation.ValidationError:
        raise HTTPException(status_code=401, detail="Incorrect email or password.")
    with session_scope() as session:
        user = session.query(User).filter_by(email=email).first()
        if not auth.verify_password(payload.password[:200], user.password_hash if user else None):
            raise HTTPException(status_code=401, detail="Incorrect email or password.")
        user.last_login_at = datetime.utcnow()
        return {"token": auth.create_token(user.id), "user": auth.public_user(user)}


@app.get("/api/me")
def me(user: User = auth.CurrentUser):
    return auth.public_user(user)


# ---------------------------------------------------------------- repositories & ingestion
@app.get("/api/repos")
def list_repos(user: User = auth.CurrentUser):
    with session_scope() as session:
        repos = session.query(Repository).filter_by(user_id=user.id).order_by(Repository.created_at.desc()).all()
        latest = {}
        for job in session.query(IngestionJob).filter_by(user_id=user.id).order_by(IngestionJob.created_at.asc()):
            latest[job.repository_id] = job
        return [_repo_dict(r, latest.get(r.id)) for r in repos]


@app.delete("/api/repos/{slug}", status_code=204)
def delete_repo(slug: str, user: User = auth.CurrentUser):
    repo = _owned_ready_repo_or_any(user, slug)
    if jobs.pending_count_for(user.id, repo.id):
        raise HTTPException(status_code=409, detail="This workspace is being indexed. Delete it after it finishes.")
    for name in ("vector", "graph"):
        try:
            client = services.get(name)
            (client.delete_repository_vectors if name == "vector" else client.delete_repository)(repo.id)
        except Exception as exc:  # noqa: BLE001
            print(f"Cleanup of {name} for {repo.id} failed: {exc}")
    with session_scope() as session:
        session.query(IngestionJob).filter_by(repository_id=repo.id).delete()
        session.delete(session.get(Repository, repo.id))


def _owned_ready_repo_or_any(user: User, slug: str) -> Repository:
    try:
        slug = validation.normalize_slug(slug)
    except validation.ValidationError as exc:
        _bad_request(exc)
    with session_scope() as session:
        repo = session.get(Repository, jobs.internal_repo_id(user.id, slug))
        if repo is None or repo.user_id != user.id:
            raise HTTPException(status_code=404, detail="That workspace doesn't exist in your library.")
        return repo


@app.post("/api/ingest", status_code=202)
def ingest_repository(payload: IngestRequest, user: User = auth.CurrentUser):
    try:
        slug = validation.normalize_slug(payload.repository_id)
        url = validation.normalize_repo_url(payload.repository_url)
    except validation.ValidationError as exc:
        _bad_request(exc)

    repo_id = jobs.internal_repo_id(user.id, slug)
    with session_scope() as session:
        if jobs.pending_count(session, user.id, repo_id):
            raise HTTPException(status_code=409, detail="This workspace is already queued or being indexed.")
        if jobs.pending_count(session, user.id) >= config.MAX_PENDING_JOBS_PER_USER:
            raise HTTPException(status_code=429, detail="You already have indexing jobs in progress. Wait for one to finish.", headers={"Retry-After": "60"})

    # Counted only once the request is otherwise valid, so typos don't burn the user's hourly allowance.
    ratelimit.enforce(f"ingest:user:{user.id}", *config.RL_INGEST, message="You've reached the indexing limit.")

    with session_scope() as session:
        job = jobs.enqueue(session, user, slug, url)
        return {"job": jobs.job_to_dict(job)}


@app.get("/api/ingest/jobs/{job_id}")
def get_job(job_id: str, user: User = auth.CurrentUser):
    with session_scope() as session:
        job = session.get(IngestionJob, job_id)
        if job is None or job.user_id != user.id:
            raise HTTPException(status_code=404, detail="Job not found.")
        return jobs.job_to_dict(job)


# ---------------------------------------------------------------- questions
def _guard_question(payload: SearchRequest, user: User):
    try:
        query = validation.validate_question(payload.query)
    except validation.ValidationError as exc:
        _bad_request(exc)
    repo = _owned_ready_repo(user, payload.repository_id)
    ratelimit.enforce(f"chat:user:{user.id}", *config.RL_CHAT, message="You're asking questions faster than the limit allows.")
    return query, repo


@app.post("/api/search/stream")
async def semantic_code_stream(payload: SearchRequest, user: User = auth.CurrentUser):
    query, repo = _guard_question(payload, user)

    async def events():
        try:
            async for event in platform.astream(query, repo.id):
                yield json.dumps(event) + "\n"
        except Exception as exc:  # noqa: BLE001 - the stream must end with a readable error, not a dropped socket
            print(f"Stream failure: {exc!r}")
            yield json.dumps({"type": "error", "text": "Something went wrong while answering. Please try again."}) + "\n"
            yield json.dumps({"type": "done"}) + "\n"

    return StreamingResponse(events(), media_type="application/x-ndjson")


@app.post("/api/search")
def semantic_code_search(payload: SearchRequest, user: User = auth.CurrentUser):
    query, repo = _guard_question(payload, user)
    return platform.answer(query, repo.id)
