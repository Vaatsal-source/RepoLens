import uuid
from datetime import datetime

from sqlalchemy import (
    Column, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint,
)
from sqlalchemy.orm import declarative_base, relationship

Base = declarative_base()


def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.utcnow()


class User(Base):
    """Account + profile. Owns repositories and ingestion jobs, so each user keeps their own library."""

    __tablename__ = "users"

    id = Column(String, primary_key=True, default=_uuid)
    email = Column(String, unique=True, nullable=False, index=True)
    password_hash = Column(String, nullable=False)
    display_name = Column(String, nullable=False)
    created_at = Column(DateTime, default=_now, nullable=False)
    last_login_at = Column(DateTime, nullable=True)

    repositories = relationship("Repository", back_populates="owner", cascade="all, delete-orphan")


class Repository(Base):
    __tablename__ = "repositories"
    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_repo_user_name"),)

    id = Column(String, primary_key=True)  # internal id, also the Pinecone namespace and Neo4j key
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    name = Column(String, nullable=False)  # the slug the user sees
    clone_url = Column(String, nullable=False)
    status = Column(String, default="queued", nullable=False)  # queued | indexing | ready | failed
    file_count = Column(Integer, default=0)
    chunk_count = Column(Integer, default=0)
    overview = Column(Text, nullable=True)  # deterministic, LLM-free summary used as pre-extracted context
    created_at = Column(DateTime, default=_now)
    indexed_at = Column(DateTime, nullable=True)

    owner = relationship("User", back_populates="repositories")
    files = relationship("FileMetadata", back_populates="repository", cascade="all, delete-orphan")


class FileMetadata(Base):
    __tablename__ = "file_metadata"

    id = Column(Integer, primary_key=True, autoincrement=True)
    repository_id = Column(String, ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False, index=True)
    relative_path = Column(String, nullable=False)
    file_extension = Column(String, nullable=False)

    repository = relationship("Repository", back_populates="files")


class IngestionJob(Base):
    """Postgres-backed queue row. Workers claim rows with FOR UPDATE SKIP LOCKED."""

    __tablename__ = "ingestion_jobs"
    __table_args__ = (Index("ix_jobs_status_created", "status", "created_at"),)

    id = Column(String, primary_key=True, default=_uuid)
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    repository_id = Column(String, nullable=False)
    repository_name = Column(String, nullable=False)
    clone_url = Column(String, nullable=False)
    status = Column(String, default="queued", nullable=False)  # queued | running | done | failed
    stage = Column(String, default="queued", nullable=False)  # queued|cloning|filtering|embedding|indexing|done
    progress_current = Column(Integer, default=0)
    progress_total = Column(Integer, default=0)
    message = Column(Text, nullable=True)
    error = Column(Text, nullable=True)
    files_indexed = Column(Integer, default=0)
    attempts = Column(Integer, default=0)
    created_at = Column(DateTime, default=_now, nullable=False)
    started_at = Column(DateTime, nullable=True)
    heartbeat_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)


class RateLimitBucket(Base):
    """Fixed-size time buckets; the limiter blends the previous and current bucket (sliding window)."""

    __tablename__ = "rate_limit_buckets"

    key = Column(String, primary_key=True)
    window_start = Column(Integer, primary_key=True)  # bucket index = floor(epoch / window_seconds)
    count = Column(Integer, default=0, nullable=False)
