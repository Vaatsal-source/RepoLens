"""Split files into retrieval-sized chunks (with line ranges and symbol names)."""
import re
from dataclasses import dataclass

from core import config

_SYMBOL_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?"
    r"(?:def|class|function\*?|interface|type|struct|enum|fn|func|trait|impl|module|const|let|var)\s+([A-Za-z_$][\w$]*)",
    re.M,
)
_BOUNDARY_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:def|class|function|interface|struct|fn|func|impl|@)\b|^#{1,3}\s"
)

# Higher number = indexed first when the chunk budget runs out.
def file_priority(path: str) -> int:
    lowered = path.lower()
    name = lowered.rsplit("/", 1)[-1]
    if name.startswith("readme"):
        return 5
    if "/test" in f"/{lowered}" or "tests/" in lowered or name.startswith("test_") or ".test." in name or ".spec." in name:
        return 1
    if lowered.endswith((".md", ".rst", ".txt")):
        return 2
    if lowered.endswith((".json", ".toml", ".yaml", ".yml", ".ini", ".cfg", ".xml")):
        return 2
    return 4


@dataclass
class Chunk:
    file_path: str
    start_line: int
    end_line: int
    text: str
    symbols: list

    @property
    def embed_text(self) -> str:
        # The path in the embedded text lets "where is auth handled?" match auth.py even if the body doesn't say so.
        return f"File: {self.file_path} (lines {self.start_line}-{self.end_line})\n{self.text}"


def chunk_file(path: str, content: str, max_chars: int = None, max_chunks: int = 12) -> list:
    max_chars = max_chars or config.CHUNK_CHARS
    lines = content.splitlines()
    chunks, buf, buf_chars, start = [], [], 0, 1

    def flush(end_line: int):
        nonlocal buf, buf_chars, start
        text = "\n".join(buf).strip("\n")
        if text.strip():
            symbols = list(dict.fromkeys(_SYMBOL_RE.findall(text)))[:12]
            chunks.append(Chunk(path, start, end_line, text, symbols))
        # carry a few lines of overlap so a function split across chunks keeps its signature context
        overlap = buf[-3:] if len(buf) > 6 else []
        start = end_line - len(overlap) + 1
        buf = list(overlap)
        buf_chars = sum(len(line) + 1 for line in buf)

    for number, line in enumerate(lines, start=1):
        line = line[:600]  # a single absurdly long line must not blow the chunk budget
        soft_limit = buf_chars >= max_chars * 0.6 and (_BOUNDARY_RE.match(line) or not line.strip())
        if buf and (buf_chars + len(line) + 1 > max_chars or soft_limit):
            flush(number - 1)
        buf.append(line)
        buf_chars += len(line) + 1
    if buf:
        flush(len(lines))

    if len(chunks) > max_chunks:  # keep the head of very large files; the rest is the least informative
        chunks = chunks[:max_chunks]
    return chunks


def build_chunks(files: list, max_total: int = None) -> tuple:
    """Return (chunks, dropped_count), preferring READMEs and source over tests and config."""
    max_total = max_total or config.MAX_CHUNKS
    ordered = sorted(files, key=lambda f: (-file_priority(f["relative_path"]), len(f["content"])))
    chunks, dropped = [], 0
    for item in ordered:
        for chunk in chunk_file(item["relative_path"], item["content"]):
            if len(chunks) < max_total:
                chunks.append(chunk)
            else:
                dropped += 1
    return chunks, dropped
