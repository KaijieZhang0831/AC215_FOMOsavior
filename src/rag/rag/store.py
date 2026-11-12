from __future__ import annotations

import os

import chromadb
from chromadb.api.models.Collection import Collection
from chromadb.utils import embedding_functions


COLLECTION_NAME = "fomo_docs"
EMBEDDING_MODEL = "all-MiniLM-L6-v2"   # what DefaultEmbeddingFunction loads (384 dimensions)


def get_chroma_path() -> str:
    return os.getenv(
        "FOMO_CHROMA_PATH",
        "./vector_db",
    )


def get_embedding_function():
    """
    Chroma's default embedding model is a small
    sentence-transformer model suitable for local development.
    """
    return embedding_functions.DefaultEmbeddingFunction()


def get_client() -> chromadb.PersistentClient:
    return chromadb.PersistentClient(
        path=get_chroma_path()
    )


def get_collection() -> Collection:
    client = get_client()

    return client.get_or_create_collection(
        name=COLLECTION_NAME,
        embedding_function=get_embedding_function(),
        metadata={"hnsw:space": "cosine"},
    )