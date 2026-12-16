import time

from google.genai import types

from core import config
from security import ratelimit
from ai.gemini_client import make_client, with_backoff


class GeminiEmbeddingClient:
    """Batched embeddings: one API request embeds up to EMBED_BATCH texts, which keeps request counts
    (and therefore quota) low. A shared database-backed limiter keeps all users under the global RPM."""

    def __init__(self, client=None, sleep=time.sleep):
        self.client = client or make_client()
        self.model = config.EMBED_MODEL
        self.dimension = config.EMBED_DIM
        self._sleep = sleep
        self._use_task_type = True  # disabled automatically if the model rejects it

    def _embed_batch(self, batch: list, is_query: bool) -> list:
        def call():
            kwargs = {"output_dimensionality": self.dimension}
            if self._use_task_type:
                kwargs["task_type"] = "CODE_RETRIEVAL_QUERY" if is_query else "RETRIEVAL_DOCUMENT"
            # One Content per text: a bare list of strings would be merged into ONE multi-part embedding.
            contents = [types.Content(parts=[types.Part(text=t)]) for t in batch]
            return self.client.models.embed_content(
                model=self.model, contents=contents, config=types.EmbedContentConfig(**kwargs)
            )

        if not ratelimit.acquire_blocking("gemini-embed", config.GEMINI_EMBED_RPM, 60, config.EMBED_MAX_WAIT_S, sleep=self._sleep):
            from ai.gemini_client import QuotaExhausted

            raise QuotaExhausted("Embedding rate budget is exhausted; try again shortly.")
        try:
            response = with_backoff(call, retries=4, base=2.0, cap=30.0, sleep=self._sleep)
        except Exception as exc:  # noqa: BLE001
            if self._use_task_type and "task" in str(exc).lower() and getattr(exc, "code", None) == 400:
                self._use_task_type = False
                response = with_backoff(call, retries=4, base=2.0, cap=30.0, sleep=self._sleep)
            else:
                raise
        vectors = [list(e.values) for e in response.embeddings]
        if len(vectors) != len(batch):  # never let a short response silently misalign vectors and chunks
            raise RuntimeError(f"Embedding API returned {len(vectors)} vectors for {len(batch)} inputs")
        return vectors

    def get_embeddings(self, texts: list, is_query: bool = False) -> list:
        vectors = []
        cleaned = [(t if t and t.strip() else " ") for t in texts]
        for start in range(0, len(cleaned), config.EMBED_BATCH):
            vectors.extend(self._embed_batch(cleaned[start : start + config.EMBED_BATCH], is_query))
        return vectors

    def get_embedding(self, text: str, is_query: bool = False) -> list:
        return self.get_embeddings([text], is_query)[0]
