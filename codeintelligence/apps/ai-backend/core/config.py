"""Central, env-driven configuration. Every limit can be overridden without code changes."""
import os


def env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


def env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


IS_PRODUCTION = bool(os.getenv("RENDER")) or os.getenv("APP_ENV", "").lower() == "production"

# --- auth ---
JWT_SECRET = os.getenv("JWT_SECRET") or ("" if IS_PRODUCTION else "dev-only-insecure-secret-change-me")
JWT_TTL_SECONDS = env_int("JWT_TTL_SECONDS", 7 * 24 * 3600)

# --- models ---
GENERATE_MODEL = os.getenv("GEMINI_GENERATE_MODEL", "gemini-2.5-flash")
FALLBACK_MODEL = os.getenv("GEMINI_FALLBACK_MODEL", "gemini-2.5-flash-lite")
EMBED_MODEL = os.getenv("GEMINI_EMBED_MODEL", "gemini-embedding-2")
EMBED_DIM = 768
GEMINI_BASE_URL = os.getenv("GEMINI_BASE_URL") or None  # point at tools/ai_proxy.py for offline testing

# --- global Gemini budget (requests per minute, shared by every user and worker) ---
GEMINI_GENERATE_RPM = env_int("GEMINI_GENERATE_RPM", 10)
GEMINI_EMBED_RPM = env_int("GEMINI_EMBED_RPM", 60)
GEN_MAX_WAIT_S = env_float("GEN_MAX_WAIT_S", 8.0)
EMBED_MAX_WAIT_S = env_float("EMBED_MAX_WAIT_S", 90.0)

# --- per-identity rate limits: (limit, window seconds) ---
RL_AUTH = (env_int("RL_AUTH_LIMIT", 10), env_int("RL_AUTH_WINDOW", 600))  # per IP
RL_INGEST = (env_int("RL_INGEST_LIMIT", 5), env_int("RL_INGEST_WINDOW", 3600))  # per user
RL_CHAT = (env_int("RL_CHAT_LIMIT", 30), env_int("RL_CHAT_WINDOW", 600))  # per user
MAX_PENDING_JOBS_PER_USER = env_int("MAX_PENDING_JOBS_PER_USER", 2)

# --- ingestion safety limits ---
ALLOWED_GIT_HOSTS = {h.strip().lower() for h in os.getenv("ALLOWED_GIT_HOSTS", "github.com").split(",") if h.strip()}
MAX_FILES = env_int("MAX_FILES", 400)
MAX_FILE_BYTES = env_int("MAX_FILE_BYTES", 200_000)
MAX_TOTAL_BYTES = env_int("MAX_TOTAL_BYTES", 6_000_000)
MAX_CHUNKS = env_int("MAX_CHUNKS", 400)
CHUNK_CHARS = env_int("CHUNK_CHARS", 1800)
EMBED_BATCH = env_int("EMBED_BATCH", 32)
CLONE_TIMEOUT_S = env_int("CLONE_TIMEOUT_S", 90)

# --- retrieval ---
RETRIEVE_CANDIDATES = env_int("RETRIEVE_CANDIDATES", 20)
RETRIEVE_TOP_K = env_int("RETRIEVE_TOP_K", 6)

# --- worker ---
WORKER_ENABLED = os.getenv("WORKER_ENABLED", "1") != "0"
JOB_STALE_SECONDS = env_int("JOB_STALE_SECONDS", 300)
JOB_MAX_ATTEMPTS = env_int("JOB_MAX_ATTEMPTS", 2)
