import os
from contextlib import contextmanager
from urllib.parse import urlparse

from core import dns_fallback
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from storage.models import Base

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")

if not DATABASE_URL:
    raise ValueError("DATABASE_URL is missing from your .env file!")

# Normalise any common Postgres URL flavour onto the installed psycopg2 driver.
for _prefix in ("postgres://", "postgresql://", "postgresql+psycopg://"):
    if DATABASE_URL.startswith(_prefix):
        DATABASE_URL = "postgresql+psycopg2://" + DATABASE_URL[len(_prefix):]
        break

_connect_args = {}
if DATABASE_URL.startswith("sqlite"):
    _connect_args["check_same_thread"] = False  # tests run the worker on another thread
else:
    # libpq does its own DNS lookup, so when the system resolver fails pass the public-DNS IP via
    # `hostaddr` (the hostname is still used for TLS/SNI, which Neon requires).
    _host = urlparse(DATABASE_URL).hostname
    if _host and not dns_fallback.system_can_resolve(_host):
        _ip = dns_fallback.resolve_ipv4(_host)
        if _ip:
            print(f"[dns_fallback] system DNS failed for {_host}; connecting via {_ip}")
            _connect_args["hostaddr"] = _ip

engine = create_engine(DATABASE_URL, pool_pre_ping=True, connect_args=_connect_args)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine, expire_on_commit=False)

# Columns added after the first release. create_all() never alters existing tables, so patch them in.
_POSTGRES_PATCHES = [
    "ALTER TABLE repositories ADD COLUMN IF NOT EXISTS user_id VARCHAR",
    "ALTER TABLE repositories ADD COLUMN IF NOT EXISTS status VARCHAR DEFAULT 'ready'",
    "ALTER TABLE repositories ADD COLUMN IF NOT EXISTS file_count INTEGER DEFAULT 0",
    "ALTER TABLE repositories ADD COLUMN IF NOT EXISTS chunk_count INTEGER DEFAULT 0",
    "ALTER TABLE repositories ADD COLUMN IF NOT EXISTS overview TEXT",
    "ALTER TABLE repositories ADD COLUMN IF NOT EXISTS created_at TIMESTAMP DEFAULT now()",
    "CREATE INDEX IF NOT EXISTS ix_repositories_user_id ON repositories (user_id)",
]


class PostgresClient:
    def __init__(self):
        self.engine = engine

    def init_tables(self):
        """Create tables that do not exist yet and patch columns added since the first release."""
        print("Syncing schemas with Postgres...")
        Base.metadata.create_all(bind=self.engine)
        if self.engine.dialect.name == "postgresql":
            with self.engine.begin() as conn:
                for stmt in _POSTGRES_PATCHES:
                    conn.execute(text(stmt))
        print("Database tables synchronized successfully!")

    def get_session(self):
        return SessionLocal()


@contextmanager
def session_scope():
    """Commit on success, roll back on error, always close."""
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
