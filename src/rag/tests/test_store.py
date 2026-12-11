"""store.get_embedding_function: Chroma's default MiniLM embedding (stubbed, so no model is downloaded)."""
from rag import store


def test_the_embedding_function_is_chromas_default(monkeypatch):
    class FakeDefaultEmbedding:
        pass

    monkeypatch.setattr(store.embedding_functions, "DefaultEmbeddingFunction", FakeDefaultEmbedding)
    assert isinstance(store.get_embedding_function(), FakeDefaultEmbedding)
