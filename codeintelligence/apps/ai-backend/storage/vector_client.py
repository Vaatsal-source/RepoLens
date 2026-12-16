import os
import time
import uuid

from dotenv import load_dotenv
from pinecone import Pinecone, ServerlessSpec

load_dotenv()


class VectorDBClient:
    """Pinecone wrapper. Each repository id is stored in its own namespace for isolation."""

    def __init__(self):
        api_key = os.getenv("PINECONE_API_KEY")
        if not api_key:
            raise ValueError("PINECONE_API_KEY is missing from your .env file!")
        self.pc = Pinecone(api_key=api_key)
        self.index_name = os.getenv("PINECONE_INDEX_NAME", "code-segments")
        self.cloud = os.getenv("PINECONE_CLOUD", "aws")
        self.region = os.getenv("PINECONE_REGION", "us-east-1")
        self._index = None
        self._ready = False

    @property
    def index(self):
        if self._index is None:
            self._index = self.pc.Index(self.index_name)
        return self._index

    def init_collection(self, vector_size=768, force_recreate=False):
        """Create the serverless index if needed, or validate its dimension."""
        if self._ready and not force_recreate:
            return
        exists = self.pc.has_index(self.index_name)
        if exists and force_recreate:
            self.pc.delete_index(self.index_name)
            self._index = None
            exists = False
        if not exists:
            print(f"Creating Pinecone index '{self.index_name}' with dimension {vector_size}...")
            self.pc.create_index(
                name=self.index_name, dimension=vector_size, metric="cosine",
                spec=ServerlessSpec(cloud=self.cloud, region=self.region),
            )
            while not self.pc.describe_index(self.index_name).status["ready"]:
                time.sleep(1)
        else:
            existing = self.pc.describe_index(self.index_name).dimension
            if existing and existing != vector_size:
                raise ValueError(
                    f"Pinecone index '{self.index_name}' has dimension {existing}, but the embedder emits "
                    f"{vector_size}. Recreate the index or set PINECONE_INDEX_NAME to a compatible one."
                )
        self._ready = True

    def make_point_id(self, repository_id, file_path, start_line=0):
        """Deterministic id: re-indexing the same chunk overwrites instead of duplicating."""
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"{repository_id}::{file_path}::{start_line}"))

    def delete_repository_vectors(self, repository_id):
        repository_id = str(repository_id or "").strip()
        if not repository_id or not self.pc.has_index(self.index_name):
            return
        try:
            self.index.delete(delete_all=True, namespace=repository_id)
        except Exception as exc:
            if "not found" not in str(exc).lower() and "404" not in str(exc):
                raise

    def upsert_many(self, repository_id, items: list, batch_size=100):
        """items: [{'id','values','metadata'}]."""
        for start in range(0, len(items), batch_size):
            self.index.upsert(vectors=items[start : start + batch_size], namespace=str(repository_id))

    def search(self, vector, repository_id, limit=20):
        response = self.index.query(vector=vector, top_k=limit, namespace=str(repository_id).strip(), include_metadata=True)
        results = []
        for match in response.matches:
            meta = match.metadata or {}
            results.append(
                {
                    "score": float(match.score),
                    "file_path": meta.get("file_path"),
                    "start_line": int(meta.get("start_line", 0)),
                    "end_line": int(meta.get("end_line", 0)),
                    "symbols": meta.get("symbols", ""),
                    "snippet": meta.get("text", ""),
                }
            )
        return results
