import os
import time
import uuid

from dotenv import load_dotenv
from pinecone import Pinecone, ServerlessSpec

load_dotenv()

PINECONE_API_KEY = os.getenv("PINECONE_API_KEY")

if not PINECONE_API_KEY:
    raise ValueError("PINECONE_API_KEY is missing from your .env file!")


class VectorDBClient:
    """Pinecone wrapper. Each repository_id is stored in its own namespace for isolation."""

    def __init__(self):
        self.pc = Pinecone(api_key=PINECONE_API_KEY)
        self.index_name = os.getenv("PINECONE_INDEX_NAME", "code-segments")
        self.cloud = os.getenv("PINECONE_CLOUD", "aws")
        self.region = os.getenv("PINECONE_REGION", "us-east-1")
        self._index = None

    @property
    def index(self):
        if self._index is None:
            self._index = self.pc.Index(self.index_name)
        return self._index

    def init_collection(self, vector_size=768, force_recreate=False):
        """Create the serverless index if needed, or validate its dimension."""
        exists = self.pc.has_index(self.index_name)

        if exists and force_recreate:
            print(f"Purging old Pinecone index '{self.index_name}'...")
            self.pc.delete_index(self.index_name)
            self._index = None
            exists = False

        if not exists:
            print(f"Creating Pinecone index '{self.index_name}' with dimension {vector_size}...")
            self.pc.create_index(
                name=self.index_name,
                dimension=vector_size,
                metric="cosine",
                spec=ServerlessSpec(cloud=self.cloud, region=self.region),
            )
            while not self.pc.describe_index(self.index_name).status["ready"]:
                time.sleep(1)
            print("Pinecone index configured successfully.")
            return

        existing_size = self.pc.describe_index(self.index_name).dimension
        if existing_size and existing_size != vector_size:
            raise ValueError(
                f"Pinecone index '{self.index_name}' has dimension {existing_size}, but the "
                f"active embedder emits {vector_size}. Recreate the index intentionally or set "
                "PINECONE_INDEX_NAME to a compatible index."
            )
        print(f"Pinecone index '{self.index_name}' is ready.")

    def make_point_id(self, repository_id, file_path):
        """Build a deterministic UUID so repo/file points never collide."""
        stable_key = f"{str(repository_id).strip()}::{str(file_path).strip()}"
        return str(uuid.uuid5(uuid.NAMESPACE_URL, stable_key))

    def delete_repository_vectors(self, repository_id):
        """Remove stale vectors when a workspace id is re-indexed."""
        repository_id = str(repository_id or "").strip()
        if not repository_id or not self.pc.has_index(self.index_name):
            return
        try:
            self.index.delete(delete_all=True, namespace=repository_id)
        except Exception as exc:
            # Deleting a namespace that does not exist yet is not an error for us.
            if "not found" not in str(exc).lower() and "404" not in str(exc):
                raise

    def upsert_code_block(self, point_id, vector, metadata):
        """Push a vector plus repo/file metadata to the repository's namespace."""
        self.index.upsert(
            vectors=[{"id": point_id, "values": vector, "metadata": metadata}],
            namespace=str(metadata["repository_id"]).strip(),
        )

    def search(self, vector, repository_id, limit=2):
        """Repo-scoped similarity search. Returns [{score, file_path, snippet}]."""
        response = self.index.query(
            vector=vector,
            top_k=limit,
            namespace=str(repository_id).strip(),
            include_metadata=True,
        )
        return [
            {
                "score": match.score,
                "file_path": (match.metadata or {}).get("file_path"),
                "snippet": (match.metadata or {}).get("content_snippet"),
            }
            for match in response.matches
        ]
