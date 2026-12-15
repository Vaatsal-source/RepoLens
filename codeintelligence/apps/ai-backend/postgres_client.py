import os
from urllib.parse import urlparse

import dns_fallback
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from dotenv import load_dotenv
from models import Base

# Force load environment variables from our backend configuration space
load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")

if not DATABASE_URL:
    raise ValueError("❌ DATABASE_URL is missing from your .env file!")

# Neon utilizes connection pooling over SSL. We explicitly pass require parameters
# to prevent handshake degradation issues over standard internet hops.
# Normalise any common Postgres URL flavour onto the installed psycopg2 driver.
for _prefix in ("postgres://", "postgresql://", "postgresql+psycopg://"):
    if DATABASE_URL.startswith(_prefix):
        DATABASE_URL = "postgresql+psycopg2://" + DATABASE_URL[len(_prefix):]
        break

# libpq does its own DNS lookup, so when the system resolver fails pass the public-DNS IP via
# `hostaddr` (the hostname is still used for TLS/SNI, which Neon requires).
_connect_args = {}
_host = urlparse(DATABASE_URL).hostname
if _host and not dns_fallback.system_can_resolve(_host):
    _ip = dns_fallback.resolve_ipv4(_host)
    if _ip:
        print(f"[dns_fallback] system DNS failed for {_host}; connecting via {_ip}")
        _connect_args["hostaddr"] = _ip

engine = create_engine(DATABASE_URL, pool_pre_ping=True, connect_args=_connect_args)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

class PostgresClient:
    def __init__(self):
        self.engine = engine

    def init_tables(self):
        """Creates all structural tables defined in models.py on your cloud Neon DB instance."""
        print("🚀 Syncing schemas with Neon Cloud Postgres...")
        Base.metadata.create_all(bind=self.engine)
        print("✨ Database tables synchronized successfully!")

    def get_session(self):
        """Spins up a clean context session layer for processing standard mutations."""
        return SessionLocal()