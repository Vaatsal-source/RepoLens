"""Input validation for everything a user can influence: repo names, clone URLs, auth fields."""
import re
from urllib.parse import urlparse

from core import config


class ValidationError(ValueError):
    """Safe to show to the user."""


SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,38}[a-z0-9]$")
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")
_PATH_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")


def normalize_slug(value) -> str:
    slug = str(value or "").strip().lower().replace(" ", "-")
    if not SLUG_RE.match(slug):
        raise ValidationError(
            "Workspace name must be 2-40 characters: lowercase letters, numbers, '-' or '_', "
            "starting and ending with a letter or number."
        )
    return slug


def normalize_repo_url(value) -> str:
    """Accept only https URLs of the form https://<allowed-host>/<owner>/<repo>[.git]."""
    raw = str(value or "").strip()
    if not raw or len(raw) > 300 or any(ord(c) < 33 or ord(c) == 127 for c in raw):
        raise ValidationError("Enter a valid repository URL.")
    parsed = urlparse(raw)
    if parsed.scheme != "https":
        raise ValidationError("Only https:// repository URLs are supported.")
    if parsed.username or parsed.password or parsed.port or parsed.query or parsed.fragment or parsed.params:
        raise ValidationError("The repository URL must not contain credentials, ports, or query strings.")
    host = (parsed.hostname or "").lower()
    if host not in config.ALLOWED_GIT_HOSTS:
        allowed = ", ".join(sorted(config.ALLOWED_GIT_HOSTS))
        raise ValidationError(f"Only repositories hosted on {allowed} are supported.")
    segments = [s for s in parsed.path.split("/") if s]
    if len(segments) != 2 or parsed.path.count("//"):
        raise ValidationError("Use the plain repository URL: https://github.com/<owner>/<repo>.")
    owner, repo = segments
    if repo.endswith(".git"):
        repo = repo[:-4]
    for part in (owner, repo):
        if part in (".", "..") or not _PATH_SEGMENT_RE.match(part) or part.startswith("-"):
            raise ValidationError("The repository owner or name contains unsupported characters.")
    return f"https://{host}/{owner}/{repo}.git"


def normalize_email(value) -> str:
    email = str(value or "").strip().lower()
    if len(email) > 254 or not EMAIL_RE.match(email):
        raise ValidationError("Enter a valid email address.")
    return email


def validate_password(value) -> str:
    password = str(value or "")
    if len(password) < 8:
        raise ValidationError("Password must be at least 8 characters.")
    if len(password.encode("utf-8")) > 72:
        raise ValidationError("Password must be at most 72 bytes.")  # bcrypt's hard limit
    return password


def validate_display_name(value) -> str:
    name = re.sub(r"\s+", " ", str(value or "")).strip()
    if not 1 <= len(name) <= 60 or any(ord(c) < 32 for c in name):
        raise ValidationError("Name must be 1-60 characters.")
    return name


def validate_question(value) -> str:
    question = str(value or "").strip()
    if not question:
        raise ValidationError("Ask a question first.")
    if len(question) > 1500:
        raise ValidationError("Questions are limited to 1,500 characters.")
    return question
