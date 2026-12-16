"""The ingestion pipeline a worker runs for one job: clone -> filter -> chunk -> embed -> index."""
import traceback
from datetime import datetime

from core import config
from core import services
from security import validation
from pipeline.chunker import build_chunks
from pipeline.cloner import CloneError, RepositoryManager
from ai.gemini_client import LLMUnavailable, QuotaExhausted
from pipeline.imports import extract_edges
from pipeline.jobs import update_job
from storage.models import FileMetadata, IngestionJob, Repository
from pipeline.overview import build_overview
from storage.postgres_client import session_scope

QUOTA_MESSAGE = "The embedding quota was reached"


class IngestionFailed(Exception):
    """Carries a message that is safe to show to the user."""


def process_job(job_id: str, cloner: RepositoryManager = None) -> None:
    cloner = cloner or RepositoryManager()
    with session_scope() as session:
        job = session.get(IngestionJob, job_id)
        repo_id, slug, url = job.repository_id, job.repository_name, job.clone_url
    repo_path = None
    try:
        # Re-validate: the queue is a trust boundary, rows may come from older code or direct DB edits.
        slug = validation.normalize_slug(slug)
        url = validation.normalize_repo_url(url)

        update_job(job_id, stage="cloning", message="Cloning repository")
        repo_path = cloner.clone_repo(url, repo_id)

        update_job(job_id, stage="filtering", message="Filtering files")
        extracted = cloner.extract_source_files(repo_path)
        if not extracted.files:
            raise IngestionFailed("No indexable source files were found in this repository.")
        chunks, dropped = build_chunks(extracted.files)
        overview = build_overview(slug, url, extracted.files)
        edges = extract_edges(extracted.files)

        embedder = services.get("embedder")
        total = len(chunks)
        update_job(job_id, stage="embedding", progress_current=0, progress_total=total, message=f"Embedding {total} code sections")
        vectors, partial = [], False
        for start in range(0, total, config.EMBED_BATCH):
            batch = chunks[start : start + config.EMBED_BATCH]
            try:
                vectors.extend(embedder.get_embeddings([c.embed_text for c in batch]))
            except (QuotaExhausted, LLMUnavailable) as exc:
                print(f"Embedding stopped early: {exc}")
                partial = True
                break
            update_job(job_id, progress_current=len(vectors), progress_total=total)
        if not vectors:
            raise IngestionFailed(f"{QUOTA_MESSAGE} before anything could be indexed. Try again in a few minutes.")
        chunks = chunks[: len(vectors)]

        update_job(job_id, stage="indexing", message="Writing to the search index")
        vector_db = services.get("vector")
        vector_db.init_collection(vector_size=config.EMBED_DIM)
        vector_db.delete_repository_vectors(repo_id)
        vector_db.upsert_many(repo_id, [
            {
                "id": vector_db.make_point_id(repo_id, c.file_path, c.start_line),
                "values": vec,
                "metadata": {
                    "repository_id": repo_id, "file_path": c.file_path, "start_line": c.start_line,
                    "end_line": c.end_line, "symbols": ", ".join(c.symbols), "text": c.text,
                },
            }
            for c, vec in zip(chunks, vectors)
        ])
        indexed_paths = sorted({c.file_path for c in chunks})

        graph_note = ""
        try:
            keep = set(indexed_paths)
            services.get("graph").replace_repository(
                repo_id, indexed_paths, [e for e in edges if e["src"] in keep and e["dst"] in keep]
            )
        except Exception as exc:  # noqa: BLE001 - search still works without the graph
            print(f"Graph indexing failed: {exc}")
            graph_note = " The import graph could not be built, so dependency questions will be less detailed."

        with session_scope() as session:
            repo = session.get(Repository, repo_id)
            session.query(FileMetadata).filter_by(repository_id=repo_id).delete()
            by_path = {f["relative_path"]: f["extension"] for f in extracted.files}
            session.add_all(FileMetadata(repository_id=repo_id, relative_path=p, file_extension=by_path[p]) for p in indexed_paths)
            repo.status, repo.overview = "ready", overview
            repo.file_count, repo.chunk_count, repo.indexed_at = len(indexed_paths), len(chunks), datetime.utcnow()

        notes = []
        if partial:
            notes.append(f"{QUOTA_MESSAGE}, so only {len(chunks)} of {total} sections were indexed. Re-index later to complete it.")
        if dropped:
            notes.append(f"{dropped} sections beyond the size limit were left out.")
        update_job(
            job_id, status="done", stage="done", finished_at=datetime.utcnow(), files_indexed=len(indexed_paths),
            progress_current=len(chunks), progress_total=total,
            message=(" ".join(notes) + graph_note).strip() or f"Indexed {len(indexed_paths)} files",
        )
    except Exception as exc:  # noqa: BLE001 - every failure is recorded on the job
        _fail(job_id, repo_id, _user_message(exc))
        if not isinstance(exc, (IngestionFailed, validation.ValidationError, CloneError)):
            traceback.print_exc()
    finally:
        cloner.cleanup(repo_path)


def _user_message(exc: Exception) -> str:
    if isinstance(exc, (IngestionFailed, validation.ValidationError, CloneError)):
        return str(exc)
    if isinstance(exc, QuotaExhausted):
        return f"{QUOTA_MESSAGE}. Try again in a few minutes."
    return "Something went wrong while indexing. Please try again."


def _fail(job_id: str, repo_id: str, message: str):
    with session_scope() as session:
        repo = session.get(Repository, repo_id)
        if repo and repo.status != "ready":  # a previous good index stays usable
            repo.status = "failed"
    update_job(job_id, status="failed", stage="failed", error=message, message=message, finished_at=datetime.utcnow())
