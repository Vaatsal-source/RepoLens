from embedding_client import GeminiEmbeddingClient
from vector_client import VectorDBClient


class SemanticSearchEngine:
    def __init__(self):
        self.embedder = GeminiEmbeddingClient()
        self.vector_db = VectorDBClient()

    def query_codebase(self, query_text: str, repository_id: str = None, limit: int = 2):
        """
        Vectorizes a question and runs a repo-scoped similarity lookup in Pinecone.
        """
        query_text = str(query_text or "").strip()
        repository_id = str(repository_id or "").strip()

        print(f"\nProcessing natural language query: '{query_text}'")

        if not repository_id:
            print("No repository_id supplied; refusing global vector search to avoid stale repo leaks.")
            return []

        print(f"Scoping workspace context filter to: '{repository_id}'")
        query_vector = self.embedder.get_embedding(query_text)

        self.vector_db.init_collection(vector_size=self.embedder.dimension)

        print("Querying vector similarity space inside Pinecone...")
        results = self.vector_db.search(query_vector, repository_id, limit=limit)

        print(f"Found {len(results)} semantically relevant source documents.\n")
        for index, hit in enumerate(results):
            print(f"Match #{index + 1} | Score: {hit['score']:.4f} | File: {hit['file_path']}")

        return results


if __name__ == "__main__":
    searcher = SemanticSearchEngine()
    searcher.query_codebase(
        query_text="Where are the main color adjustments and margins defined?",
        repository_id="example-workspace",
        limit=1,
    )
