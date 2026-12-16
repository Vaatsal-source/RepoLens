"""Lazy singletons for external services. Tests swap them with in-memory fakes via override()."""
_instances = {}
_factories = {}


def _default_factories():
    def embedder():
        from ai.embedding_client import GeminiEmbeddingClient
        return GeminiEmbeddingClient()

    def vector():
        from storage.vector_client import VectorDBClient
        return VectorDBClient()

    def graph():
        from storage.graph_client import GraphDBClient
        return GraphDBClient()

    return {"embedder": embedder, "vector": vector, "graph": graph}


def get(name: str):
    if name not in _instances:
        factory = _factories.get(name) or _default_factories()[name]
        _instances[name] = factory()
    return _instances[name]


def override(name: str, instance):
    _instances[name] = instance


def reset():
    _instances.clear()
