"""Clones a repository defensively and returns only the files that are safe and useful to index."""
import fnmatch
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from core import config

IGNORED_FOLDERS = {
    "node_modules", ".git", "build", "dist", "bin", "obj", "venv", ".venv", "env", "__pycache__",
    "target", ".next", ".vercel", "vendor", "coverage", ".idea", ".vscode", ".gradle", "out",
    "site-packages", ".pytest_cache", ".mypy_cache", "bower_components",
}

# Text/code types worth indexing. Anything else (images, archives, binaries, fonts, ...) is skipped.
ALLOWED_EXTENSIONS = {
    ".py", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".java", ".kt", ".go", ".rs", ".rb", ".php",
    ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".swift", ".scala", ".sh", ".bash", ".ps1", ".sql",
    ".html", ".css", ".scss", ".vue", ".svelte", ".md", ".rst", ".txt", ".json", ".toml", ".yaml",
    ".yml", ".ini", ".cfg", ".xml", ".gradle", ".lua", ".dart", ".r", ".ipynb",
}
ALLOWED_NAMES = {"dockerfile", "makefile", "procfile", "readme", "license"}

LOCKFILES = {
    "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "pipfile.lock", "cargo.lock",
    "composer.lock", "gemfile.lock", "go.sum", "bun.lockb", "uv.lock",
}

# Files that commonly hold secrets: never read, never embed, never send to a third-party LLM.
SENSITIVE_PATTERNS = [
    ".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keystore", "id_rsa*", "id_dsa*",
    "id_ecdsa*", "id_ed25519*", "*.kdbx", ".npmrc", ".pypirc", ".netrc", "credentials*", "*secret*",
    "*.tfstate", "*.tfvars", "service-account*.json",
]
SENSITIVE_ALLOW = {".env.example", ".env.sample", ".env.template"}

SECRET_CONTENT_RE = re.compile(
    r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"
    r"|AKIA[0-9A-Z]{16}"
    r"|ghp_[A-Za-z0-9]{36}"
    r"|github_pat_[A-Za-z0-9_]{50,}"
    r"|AIza[0-9A-Za-z_\-]{35}"
    r"|sk-[A-Za-z0-9]{32,}"
    r"|xox[baprs]-[A-Za-z0-9-]{10,}"
)


class CloneError(Exception):
    """Cloning failed (missing repo, private repo, timeout, git not installed). Message is user-safe."""


@dataclass
class ExtractResult:
    files: list = field(default_factory=list)
    skipped: dict = field(default_factory=dict)  # reason -> count

    def skip(self, reason: str):
        self.skipped[reason] = self.skipped.get(reason, 0) + 1


def is_sensitive_name(name: str) -> bool:
    lowered = name.lower()
    if lowered in SENSITIVE_ALLOW:
        return False
    return any(fnmatch.fnmatch(lowered, pattern) for pattern in SENSITIVE_PATTERNS)


class RepositoryManager:
    def __init__(self, base_download_dir="repolens_repos"):
        # Clone outside the project folder so the dev server's auto-reload does not restart
        # (and drop the request) while files are being written.
        self.base_dir = Path(tempfile.gettempdir()) / base_download_dir
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def _target_path(self, folder_name: str) -> Path:
        target = (self.base_dir / folder_name).resolve()
        # Defence in depth: whatever the caller passed, the clone must stay inside base_dir.
        if self.base_dir.resolve() not in target.parents:
            raise ValueError("Refusing to use a clone path outside the working directory.")
        return target

    def clone_repo(self, repo_url: str, folder_name: str) -> Path:
        """Shallow clone over https only. The URL must already have passed validation.normalize_repo_url."""
        target = self._target_path(folder_name)
        if target.exists():
            shutil.rmtree(target, onerror=self._remove_readonly)
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": "https"}
        command = [
            "git",
            "-c", "core.symlinks=false",         # symlinks become plain files: nothing can point outside the clone
            "-c", f"core.hooksPath={os.devnull}",  # never run hooks from the cloned repo
            "clone", "--depth=1", "--single-branch", "--no-tags", "--",
            repo_url, str(target),
        ]
        try:
            subprocess.run(command, env=env, capture_output=True, text=True, timeout=config.CLONE_TIMEOUT_S, check=True)
        except subprocess.TimeoutExpired:
            shutil.rmtree(target, ignore_errors=True)
            raise CloneError(f"Cloning took longer than {config.CLONE_TIMEOUT_S} seconds. The repository may be too large.")
        except subprocess.CalledProcessError as exc:
            print(f"git clone failed: {exc.stderr.strip()[-300:]}")
            raise CloneError("Could not clone that repository. Check that it exists and is public.")
        except FileNotFoundError:
            raise CloneError("git is not installed on the server.")
        return target

    def extract_source_files(self, repo_path) -> ExtractResult:
        """Walk the clone and keep only small, text, non-sensitive source files within the size budgets."""
        root = Path(repo_path).resolve()
        result = ExtractResult()
        total_bytes = 0

        for current, dirs, names in os.walk(root, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d not in IGNORED_FOLDERS and not os.path.islink(os.path.join(current, d)))
            for name in sorted(names):
                path = Path(current) / name
                lowered = name.lower()

                if os.path.islink(path):
                    result.skip("symlink")
                    continue
                if is_sensitive_name(name):
                    result.skip("sensitive filename")
                    continue
                if lowered in LOCKFILES or lowered.endswith((".min.js", ".min.css", ".map", ".lock")):
                    result.skip("generated or lockfile")
                    continue
                suffix = path.suffix.lower()
                if suffix not in ALLOWED_EXTENSIONS and lowered not in ALLOWED_NAMES:
                    result.skip("unsupported type")
                    continue
                try:
                    resolved = path.resolve(strict=True)
                    if root not in resolved.parents:
                        result.skip("outside repository")
                        continue
                    size = resolved.stat().st_size
                    if size == 0:
                        continue
                    if size > config.MAX_FILE_BYTES:
                        result.skip("too large")
                        continue
                    if len(result.files) >= config.MAX_FILES or total_bytes + size > config.MAX_TOTAL_BYTES:
                        result.skip("repository size limit")
                        continue
                    raw = resolved.read_bytes()
                except OSError:
                    result.skip("unreadable")
                    continue

                if b"\x00" in raw[:4096]:
                    result.skip("binary")
                    continue
                try:
                    content = raw.decode("utf-8")
                except UnicodeDecodeError:
                    result.skip("not utf-8")
                    continue
                lines = content.count("\n") + 1
                if len(content) / lines > 400:  # minified or generated blobs
                    result.skip("generated or lockfile")
                    continue
                if SECRET_CONTENT_RE.search(content):
                    result.skip("contains secrets")
                    continue

                total_bytes += size
                result.files.append(
                    {
                        "relative_path": resolved.relative_to(root).as_posix(),
                        "extension": suffix,
                        "content": content,
                    }
                )

        print(f"Found {len(result.files)} indexable files; skipped: {result.skipped}")
        return result

    @staticmethod
    def _remove_readonly(func, path, excinfo):
        """Force-writable so Windows can delete read-only git objects."""
        os.chmod(path, 0o777)
        func(path)

    def cleanup(self, repo_path):
        if not repo_path:
            return
        try:
            target = Path(repo_path).resolve()
            if self.base_dir.resolve() in target.parents and target.exists():
                shutil.rmtree(target, onerror=self._remove_readonly)
        except Exception as exc:
            print(f"Minor warning during cleanup: {exc}")
