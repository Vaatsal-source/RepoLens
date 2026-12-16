"""Hybrid retrieval: Pinecone vector search for recall, then a free lexical rerank for precision."""
import math
import re
from collections import OrderedDict

from core import config
from core import services

_STOPWORDS = set(
    "a an and are as at be by can do does for from how i in is it its of on or that the this to was what "
    "when where which who why with you your about tell me show explain repo repository code file files".split()
)
_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9]+")
_QUERY_VECTOR_CACHE = OrderedDict()  # identical questions never pay for a second embedding call


def tokenize(text: str) -> list:
    tokens = []
    for word in _TOKEN_RE.findall(text or ""):
        parts = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", word).replace("_", " ").lower().split()
        tokens.extend(p for p in parts if len(p) > 1 and p not in _STOPWORDS)
        lowered = word.lower()
        if lowered not in _STOPWORDS and len(lowered) > 1:
            tokens.append(lowered)
    return tokens


def rerank(query: str, candidates: list, alpha: float = 0.65) -> list:
    """Blend normalised vector score with a BM25-style lexical score over text, path and symbols."""
    if not candidates:
        return []
    q_tokens = set(tokenize(query))
    docs = []
    for c in candidates:
        body = tokenize(c.get("snippet", ""))
        meta = tokenize(f"{c.get('file_path', '')} {c.get('symbols', '')}")
        docs.append((body, meta))
    n = len(candidates)
    df = {t: sum(1 for body, meta in docs if t in body or t in meta) for t in q_tokens}
    avg_len = sum(len(body) for body, _ in docs) / n or 1

    lexical = []
    for body, meta in docs:
        score = 0.0
        for t in q_tokens:
            idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
            tf = body.count(t)
            score += idf * (tf * 2.2) / (tf + 1.2 * (0.25 + 0.75 * len(body) / avg_len)) if tf else 0.0
            score += idf * 1.5 * (t in meta)  # a hit in the path or a symbol name is worth more than body text
        lexical.append(score)

    max_lex = max(lexical) or 1.0
    vec_scores = [c["score"] for c in candidates]
    hi = max(vec_scores) or 1.0  # relative to the best hit: tiny cosine gaps stay tiny, unlike min-max scaling
    ranked = []
    for c, lex in zip(candidates, lexical):
        blended = alpha * max(0.0, c["score"] / hi) + (1 - alpha) * (lex / max_lex)
        ranked.append({**c, "rank_score": round(blended, 4)})
    return sorted(ranked, key=lambda c: c["rank_score"], reverse=True)


def select_context(ranked: list, limit: int, max_per_file: int = 2, max_chars: int = 9000) -> list:
    """Take the best chunks while diversifying across files and respecting a character budget."""
    picked, per_file, chars = [], {}, 0
    for c in ranked:
        if len(picked) >= limit:
            break
        path = c["file_path"]
        if per_file.get(path, 0) >= max_per_file:
            continue
        if any(p["file_path"] == path and not (c["end_line"] < p["start_line"] or c["start_line"] > p["end_line"]) for p in picked):
            continue  # overlapping lines from the same file add nothing
        if chars + len(c["snippet"]) > max_chars and picked:
            break
        picked.append(c)
        per_file[path] = per_file.get(path, 0) + 1
        chars += len(c["snippet"])
    return picked


def query_codebase(query_text: str, repository_id: str, limit: int = None, max_chars: int = 9000) -> list:
    query_text = str(query_text or "").strip()
    repository_id = str(repository_id or "").strip()
    if not repository_id or not query_text:
        return []  # never search without an explicit workspace scope

    cache_key = re.sub(r"\s+", " ", query_text.lower())
    vector = _QUERY_VECTOR_CACHE.get(cache_key)
    if vector is None:
        vector = services.get("embedder").get_embedding(query_text, is_query=True)
        _QUERY_VECTOR_CACHE[cache_key] = vector
        while len(_QUERY_VECTOR_CACHE) > 256:
            _QUERY_VECTOR_CACHE.popitem(last=False)

    services.get("vector").init_collection(vector_size=config.EMBED_DIM)
    candidates = services.get("vector").search(vector, repository_id, limit=config.RETRIEVE_CANDIDATES)
    return select_context(rerank(query_text, candidates), limit or config.RETRIEVE_TOP_K, max_chars=max_chars)
