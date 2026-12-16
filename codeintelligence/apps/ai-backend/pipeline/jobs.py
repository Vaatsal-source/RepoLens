"""Postgres-backed ingestion queue.

Producers insert an `ingestion_jobs` row (status=queued). Workers claim rows with
SELECT ... FOR UPDATE SKIP LOCKED, so any number of worker threads or server instances can run without
double-processing a job. A heartbeat lets a worker detect jobs abandoned by a crashed process and re-queue them."""
import threading
import time
import traceback
from datetime import datetime, timedelta

from sqlalchemy import select

from core import config
from storage.models import IngestionJob, Repository
from storage.postgres_client import session_scope

ACTIVE = ("queued", "running")


def internal_repo_id(user_id: str, slug: str) -> str:
    return f"{user_id.replace('-', '')[:10]}-{slug}"


def enqueue(session, user, slug: str, clone_url: str) -> IngestionJob:
    """Create (or reset) the repository row and queue a job. Caller has validated inputs and limits."""
    repo_id = internal_repo_id(user.id, slug)
    repo = session.get(Repository, repo_id)
    if repo is None:
        repo = Repository(id=repo_id, user_id=user.id, name=slug, clone_url=clone_url, status="queued")
        session.add(repo)
    else:
        repo.clone_url = clone_url
        repo.status = "queued" if repo.status != "ready" else "ready"  # an old index keeps serving until replaced
    job = IngestionJob(user_id=user.id, repository_id=repo_id, repository_name=slug, clone_url=clone_url, message="Waiting for a free worker")
    session.add(job)
    session.flush()
    return job


def pending_count(session, user_id: str, repo_id: str = None) -> int:
    query = session.query(IngestionJob).filter(IngestionJob.user_id == user_id, IngestionJob.status.in_(ACTIVE))
    if repo_id:
        query = query.filter(IngestionJob.repository_id == repo_id)
    return query.count()


def pending_count_for(user_id: str, repo_id: str) -> int:
    with session_scope() as session:
        return pending_count(session, user_id, repo_id)


def claim_next():
    """Atomically take the oldest queued job. Returns its id or None."""
    with session_scope() as session:
        job = session.execute(
            select(IngestionJob).where(IngestionJob.status == "queued").order_by(IngestionJob.created_at).limit(1).with_for_update(skip_locked=True)
        ).scalar_one_or_none()
        if job is None:
            return None
        now = datetime.utcnow()
        job.status, job.stage, job.attempts = "running", "cloning", (job.attempts or 0) + 1
        job.started_at = job.heartbeat_at = now
        job.message = "Starting"
        repo = session.get(Repository, job.repository_id)
        if repo and repo.status != "ready":
            repo.status = "indexing"
        return job.id


def update_job(job_id: str, **fields):
    with session_scope() as session:
        job = session.get(IngestionJob, job_id)
        if job:
            for key, value in fields.items():
                setattr(job, key, value)
            job.heartbeat_at = datetime.utcnow()


def recover_stale(now: datetime = None) -> int:
    """Re-queue jobs whose worker stopped heartbeating; fail them after JOB_MAX_ATTEMPTS."""
    cutoff = (now or datetime.utcnow()) - timedelta(seconds=config.JOB_STALE_SECONDS)
    count = 0
    with session_scope() as session:
        stale = session.query(IngestionJob).filter(IngestionJob.status == "running", IngestionJob.heartbeat_at < cutoff).all()
        for job in stale:
            count += 1
            if (job.attempts or 0) >= config.JOB_MAX_ATTEMPTS:
                job.status, job.stage, job.finished_at = "failed", "failed", datetime.utcnow()
                job.error = "Indexing was interrupted several times. Please try again."
                repo = session.get(Repository, job.repository_id)
                if repo and repo.status != "ready":
                    repo.status = "failed"
            else:
                job.status, job.stage, job.message = "queued", "queued", "Re-queued after an interruption"
    return count


def job_to_dict(job: IngestionJob) -> dict:
    return {
        "id": job.id, "repository_id": job.repository_name, "status": job.status, "stage": job.stage,
        "progress_current": job.progress_current or 0, "progress_total": job.progress_total or 0,
        "message": job.message, "error": job.error, "files_indexed": job.files_indexed or 0,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }


class Worker:
    """Polls the queue on a background thread. Safe to run in every server instance."""

    def __init__(self, process, poll_seconds: float = 1.0, name: str = "ingest-worker"):
        self.process = process
        self.poll_seconds = poll_seconds
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name=name, daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        last_recovery = 0.0
        while not self._stop.is_set():
            try:
                if time.monotonic() - last_recovery > 60:
                    recover_stale()
                    last_recovery = time.monotonic()
                job_id = claim_next()
                if job_id is None:
                    self._stop.wait(self.poll_seconds)
                    continue
                self.process(job_id)
            except Exception:  # noqa: BLE001 - the loop must survive any single failure
                traceback.print_exc()
                self._stop.wait(self.poll_seconds * 3)
