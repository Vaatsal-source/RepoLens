"""End-to-end through the real code paths, with the AI proxy standing in for Gemini and fakes for Pinecone/Neo4j."""
import math
from pathlib import Path

import pytest

from ai import agent_engine
from core import config
from pipeline import ingestion
from pipeline import jobs
from core import services
from pipeline.cloner import ExtractResult
from ai.embedding_client import GeminiEmbeddingClient
from ai.gemini_client import QuotaExhausted
from ai.llm import LLM
from storage.models import IngestionJob, Repository, User
from storage.postgres_client import session_scope
from tests.conftest import SAMPLE_REPO


class FakeCloner:
    base_dir = Path(".")

    def __init__(self, files=None):
        self.files = files if files is not None else SAMPLE_REPO

    def clone_repo(self, url, folder):
        return Path(".")

    def extract_source_files(self, path):
        return ExtractResult(files=[dict(f) for f in self.files])

    def cleanup(self, path):
        pass


@pytest.fixture
def user():
    with session_scope() as s:
        u = User(email="a@b.co", password_hash="x", display_name="Ann")
        s.add(u)
        s.flush()
        return u


@pytest.fixture
def embedder(no_sleep):
    emb = GeminiEmbeddingClient(sleep=no_sleep)
    services.override("embedder", emb)
    return emb


def run_ingest(user, files=None, slug="shop"):
    with session_scope() as s:
        job = jobs.enqueue(s, user, slug, "https://github.com/x/shop.git")
        job_id = job.id
    assert jobs.claim_next() == job_id
    ingestion.process_job(job_id, cloner=FakeCloner(files))
    with session_scope() as s:
        return s.get(IngestionJob, job_id), jobs.internal_repo_id(user.id, slug)


def test_ingest_uses_batched_embeddings_and_builds_everything(user, embedder, proxy):
    job, repo_id = run_ingest(user)
    assert job.status == "done" and job.stage == "done" and job.files_indexed == 4
    # 4 tiny files -> chunks fit one batch -> ONE embedding request, not one per file.
    assert proxy.requests("embed") == 1
    with session_scope() as s:
        repo = s.get(Repository, repo_id)
        assert repo.status == "ready" and repo.file_count == 4 and "Python" in repo.overview
    graph = services.get("graph").repos[repo_id]
    assert {"src": "shop/cart.py", "dst": "shop/pricing.py"} in graph["edges"]


def test_ingest_is_idempotent(user, embedder):
    run_ingest(user)
    first = {k for k in services.get("vector").ns[jobs.internal_repo_id(user.id, "shop")]}
    with session_scope() as s:  # re-queue the same workspace
        s.query(IngestionJob).delete()
    run_ingest(user)
    assert {k for k in services.get("vector").ns[jobs.internal_repo_id(user.id, "shop")]} == first


def test_embedding_quota_exhaustion_degrades_to_partial_index(user, embedder, proxy, monkeypatch):
    monkeypatch.setattr(config, "EMBED_BATCH", 2)
    big = [{"relative_path": f"src/m{i}.py", "extension": ".py", "content": f"def f{i}():\n    return {i}\n"} for i in range(8)]
    embedder_calls = {"n": 0}
    real = embedder.get_embeddings

    def flaky(texts, is_query=False):
        embedder_calls["n"] += 1
        if embedder_calls["n"] == 3:  # third batch hits a persistent quota wall
            raise QuotaExhausted("429")
        return real(texts, is_query)

    embedder.get_embeddings = flaky
    job, repo_id = run_ingest(user, big)
    assert job.status == "done" and "quota" in job.message and job.files_indexed < 8
    with session_scope() as s:
        assert s.get(Repository, repo_id).status == "ready"


def test_total_quota_failure_fails_job_with_friendly_message(user, embedder, proxy):
    proxy.configure(fail_next=999)
    job, repo_id = run_ingest(user)
    assert job.status == "failed" and "quota" in job.error.lower() and "Traceback" not in job.error
    with session_scope() as s:
        assert s.get(Repository, repo_id).status == "failed"


def test_failed_reindex_keeps_previous_good_index(user, embedder, proxy):
    run_ingest(user)
    with session_scope() as s:
        s.query(IngestionJob).delete()
    proxy.configure(fail_next=999)
    job, repo_id = run_ingest(user)
    assert job.status == "failed"
    with session_scope() as s:
        assert s.get(Repository, repo_id).status == "ready"
    assert services.get("vector").ns[repo_id]  # old vectors untouched


def test_queue_claims_each_job_once_and_in_order(user):
    with session_scope() as s:
        first = jobs.enqueue(s, user, "one", "https://github.com/x/one.git").id
        second = jobs.enqueue(s, user, "two", "https://github.com/x/two.git").id
    assert jobs.claim_next() == first
    assert jobs.claim_next() == second
    assert jobs.claim_next() is None


def test_stale_running_jobs_are_requeued_then_failed(user):
    from datetime import datetime, timedelta

    with session_scope() as s:
        job_id = jobs.enqueue(s, user, "one", "https://github.com/x/one.git").id
    jobs.claim_next()
    later = datetime.utcnow() + timedelta(seconds=config.JOB_STALE_SECONDS + 5)
    assert jobs.recover_stale(now=later) == 1
    with session_scope() as s:
        assert s.get(IngestionJob, job_id).status == "queued"
    jobs.claim_next()
    jobs.recover_stale(now=later + timedelta(seconds=config.JOB_STALE_SECONDS + 5))
    with session_scope() as s:
        assert s.get(IngestionJob, job_id).status == "failed"


# ---------------------------------------------------------------- question answering
@pytest.fixture
def indexed(user, embedder):
    run_ingest(user)
    return jobs.internal_repo_id(user.id, "shop")


def platform(no_sleep):
    return agent_engine.CodeIntelAgenticPlatform(llm=LLM(sleep=no_sleep))


def test_a_question_costs_one_embedding_and_one_generation(indexed, proxy, no_sleep):
    proxy.configure()
    before_embed, before_gen = proxy.requests("embed"), proxy.requests("generate")
    out = platform(no_sleep).answer("Where is the discount applied to the total?", indexed)
    assert "[mock answer]" in out["answer"]
    assert proxy.requests("embed") - before_embed == 1
    assert proxy.requests("generate") - before_gen == 1  # old flow spent 3 LLM calls per question
    assert out["sources"][0]["file_path"] == "shop/pricing.py"


def test_repeat_question_is_served_from_cache_for_free(indexed, proxy, no_sleep):
    p = platform(no_sleep)
    p.answer("how does checkout work", indexed)
    spent = proxy.stats()["total_requests"]
    again = p.answer("How does   checkout work", indexed)
    assert again["answer"].startswith("[mock answer]")
    assert proxy.requests("generate") == 1
    # only the query-vector cache and answer cache are involved: nothing new was requested at all
    assert proxy.stats()["total_requests"] == spent


def test_transient_429s_are_retried_with_backoff(indexed, proxy, no_sleep):
    waits = []
    p = agent_engine.CodeIntelAgenticPlatform(llm=LLM(sleep=waits.append))
    p.answer("warm the embedding cache", indexed)  # embeddings done; now only generation can fail
    agent_engine._ANSWER_CACHE.clear()
    proxy.configure(fail_next=2)
    out = p.answer("warm the embedding cache", indexed)
    assert out["answer"].startswith("[mock answer]") and len(waits) == 2
    assert waits[1] > waits[0] * 0.9  # exponential growth (with jitter)


def test_persistent_429_falls_back_to_extractive_answer_with_notice(indexed, proxy, no_sleep):
    p = platform(no_sleep)
    p.answer("what does the cart do", indexed)  # populate vectors cache
    agent_engine._ANSWER_CACHE.clear()
    proxy.configure(fail_next=999)
    out = p.answer("what does the cart do", indexed)
    assert "rate-limited" in out["answer"] and "shop/cart.py" in out["answer"]
    assert any("rate-limited" in n for n in out["notices"])


def test_global_generation_budget_blocks_before_calling_the_api(indexed, proxy, no_sleep, monkeypatch):
    from security import ratelimit

    monkeypatch.setattr(config, "GEMINI_GENERATE_RPM", 1)
    monkeypatch.setattr(config, "GEN_MAX_WAIT_S", 0)
    p = platform(no_sleep)
    p.answer("how is the cart total computed", indexed)
    agent_engine._ANSWER_CACHE.clear()
    spent = proxy.requests("generate")
    out = p.answer("how is the cart total computed", indexed)
    assert "rate-limited" in out["answer"]
    assert proxy.requests("generate") == spent  # the limiter saved the call


def test_embedding_outage_still_answers_from_overview_and_filenames(indexed, proxy, no_sleep):
    proxy.configure(fail_next=999)
    out = platform(no_sleep).answer("tell me about auth", indexed)
    assert out["answer"] and "shop/auth.py" in out["answer"]
    assert any("matched files by name" in n for n in out["notices"])


def test_query_types_route_to_different_context(no_sleep):
    assert agent_engine.classify_query("are there any bugs or security issues?") == "bug_hunt"
    assert agent_engine.classify_query("explain the architecture and dependencies") == "architecture"
    assert agent_engine.classify_query("what is this repo about?") == "documentation"
    assert agent_engine.classify_query("how does apply_discount work") == "code"


@pytest.mark.asyncio_free
def test_stream_events_and_import_graph_context(indexed, proxy, no_sleep):
    import asyncio

    async def collect():
        return [e async for e in platform(no_sleep).astream("what imports pricing and how does it connect?", indexed)]

    events = asyncio.run(collect())
    kinds = [e["type"] for e in events]
    assert kinds[0] == "status" and kinds[-1] == "done" and "sources" in kinds and "token" in kinds
    assert proxy.requests("stream") == 1
