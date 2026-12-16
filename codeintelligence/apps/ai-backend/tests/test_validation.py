import os

import pytest

from core import config
from security import validation as v
from pipeline.cloner import RepositoryManager, is_sensitive_name


@pytest.mark.parametrize("url", [
    "http://github.com/a/b", "https://evil.com/a/b", "https://github.com/a", "https://github.com/a/b/c",
    "https://user:pw@github.com/a/b", "https://github.com:8443/a/b", "https://github.com/a/b?x=1", "https://github.com/../b",
    "file:///etc/passwd", "ssh://git@github.com/a/b", "https://github.com/a/b;rm -rf", "https://github.com/-u/b",
    "https://github.com.evil.com/a/b", "https://github.com//a/b", "", "https://github.com/a/b c",
])
def test_rejects_malicious_urls(url):
    with pytest.raises(v.ValidationError):
        v.normalize_repo_url(url)


def test_accepts_and_canonicalises_github_urls():
    assert v.normalize_repo_url("https://github.com/octocat/Spoon-Knife") == "https://github.com/octocat/Spoon-Knife.git"
    assert v.normalize_repo_url(" https://GitHub.com/a/b.git/ ") == "https://github.com/a/b.git"


@pytest.mark.parametrize("slug", ["../x", "a/b", "a\\b", "x", "-ab", "ab-", "a" * 41, "a b!", "", "..", "con%00"])
def test_rejects_bad_workspace_names(slug):
    with pytest.raises(v.ValidationError):
        v.normalize_slug(slug)


def test_slug_is_normalised():
    assert v.normalize_slug("My Repo") == "my-repo"


def test_password_and_email_rules():
    with pytest.raises(v.ValidationError):
        v.validate_password("short")
    with pytest.raises(v.ValidationError):
        v.validate_password("x" * 73)
    with pytest.raises(v.ValidationError):
        v.normalize_email("not-an-email")
    assert v.normalize_email(" A@B.co ") == "a@b.co"


def test_sensitive_names():
    assert is_sensitive_name(".env") and is_sensitive_name(".env.local") and is_sensitive_name("id_rsa")
    assert is_sensitive_name("server.pem") and is_sensitive_name("my_secrets.json")
    assert not is_sensitive_name(".env.example") and not is_sensitive_name("main.py")


def test_extractor_filters_dangerous_and_useless_files(tmp_path):
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "node_modules" / "x").mkdir(parents=True)
    (root / "src" / "app.py").write_text("print('hi')\n")
    (root / ".env").write_text("API_KEY=abc\n")
    (root / "key.pem").write_text("-----BEGIN PRIVATE KEY-----\n")
    (root / "src" / "leak.py").write_text('KEY = "AKIAABCDEFGHIJKLMNOP"\n')
    (root / "logo.png").write_bytes(b"\x89PNG\x00\x00")
    (root / "src" / "big.py").write_text("x = 1\n" * 200_000)
    (root / "src" / "blob.js").write_text("a" * 5000)  # one 5000-char line: minified-looking
    (root / "node_modules" / "x" / "i.js").write_text("module.exports = 1")
    (root / "package-lock.json").write_text("{}")
    outside = tmp_path / "outside.txt"
    outside.write_text("top secret")
    try:
        os.symlink(outside, root / "src" / "link.py")
    except (OSError, NotImplementedError):
        pass  # symlinks need privileges on Windows; the other cases still run

    manager = RepositoryManager()
    result = manager.extract_source_files(root)
    assert [f["relative_path"] for f in result.files] == ["src/app.py"]
    assert result.skipped.get("sensitive filename") == 2
    assert result.skipped.get("contains secrets") == 1
    assert result.skipped.get("too large") == 1


def test_clone_path_cannot_escape_working_directory():
    manager = RepositoryManager()
    with pytest.raises(ValueError):
        manager._target_path("../../etc")
    assert manager._target_path("abc-repo").parent == manager.base_dir.resolve()


def test_file_count_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MAX_FILES", 3)
    for i in range(10):
        (tmp_path / f"f{i}.py").write_text("x = 1\n")
    result = RepositoryManager().extract_source_files(tmp_path)
    assert len(result.files) == 3 and result.skipped["repository size limit"] == 7


def test_clone_is_hardened_and_failures_are_user_safe(monkeypatch):
    import subprocess

    import pytest as _pytest

    from pipeline.cloner import CloneError

    seen = {}

    def fake_run(cmd, env=None, timeout=None, **kw):
        seen.update(cmd=cmd, env=env, timeout=timeout)
        raise subprocess.CalledProcessError(128, cmd, stderr="fatal: repository not found")

    monkeypatch.setattr(subprocess, "run", fake_run)
    manager = RepositoryManager()
    with _pytest.raises(CloneError, match="exists and is public"):
        manager.clone_repo("https://github.com/a/b.git", "hardening-probe")
    cmd = " ".join(seen["cmd"])
    assert "core.symlinks=false" in cmd and "core.hooksPath=" in cmd and "--depth=1" in cmd and "--no-tags" in cmd
    assert seen["env"]["GIT_ALLOW_PROTOCOL"] == "https" and seen["env"]["GIT_TERMINAL_PROMPT"] == "0"
    assert seen["timeout"] == config.CLONE_TIMEOUT_S

    def slow(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, 1)

    monkeypatch.setattr(subprocess, "run", slow)
    with _pytest.raises(CloneError, match="longer than"):
        manager.clone_repo("https://github.com/a/b.git", "hardening-probe")
