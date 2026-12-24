"""
Embeddings for RAG: text-embedding-3-small (1536 dimensions, matching the
vector(1536) column in schema.sql).

EMBEDDINGS_PROVIDER picks where the model is called:
- "openrouter" (default): through OpenRouter, with the same key the chat
  model uses (OPENAI_API_KEY in this project holds an OpenRouter key).
- "openai": directly at OpenAI, with OPENAI_EMBEDDINGS_API_KEY
  (requires prepaid credits on the OpenAI account).
Both serve the same model, so switching providers needs no re-indexing.
"""
import os
from functools import lru_cache

from openai import OpenAI, OpenAIError

EMBEDDING_DIM = 1536
# OpenAI accepts up to 2048 inputs per request; 256 keeps requests modest.
BATCH_SIZE = 256

_PROVIDERS = {
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "model": "openai/text-embedding-3-small",
        "key_vars": ("OPENAI_API_KEY", "OPEN_AI_API_KEY"),
    },
    "openai": {
        "base_url": None,
        "model": "text-embedding-3-small",
        "key_vars": ("OPENAI_EMBEDDINGS_API_KEY",),
    },
}


class EmbeddingError(Exception):
    """Embeddings are unavailable (no key, no credits, rate limit, network)."""


def _provider() -> dict:
    name = os.getenv("EMBEDDINGS_PROVIDER", "openrouter").lower()
    if name not in _PROVIDERS:
        raise EmbeddingError(f"Unknown EMBEDDINGS_PROVIDER {name!r}; use one of {sorted(_PROVIDERS)}")
    return _PROVIDERS[name]


@lru_cache(maxsize=1)
def _client() -> tuple[OpenAI, str]:
    provider = _provider()
    key = next((os.getenv(v) for v in provider["key_vars"] if os.getenv(v)), None)
    if not key:
        raise EmbeddingError(f"No embeddings API key: set {' or '.join(provider['key_vars'])}")
    # max_retries: the SDK backs off and retries 429s and 5xx on its own.
    client = OpenAI(api_key=key, base_url=provider["base_url"], max_retries=3, timeout=30)
    return client, provider["model"]


def embed_texts(texts: list[str]) -> list[list[float]]:
    """Embeds texts in as few requests as possible, preserving order."""
    if not texts:
        return []
    client, model = _client()
    vectors: list[list[float]] = []
    try:
        for i in range(0, len(texts), BATCH_SIZE):
            resp = client.embeddings.create(model=model, input=texts[i:i + BATCH_SIZE])
            vectors.extend(d.embedding for d in sorted(resp.data, key=lambda d: d.index))
    except OpenAIError as e:
        raise EmbeddingError(f"Embedding request failed: {e}") from e

    if any(len(v) != EMBEDDING_DIM for v in vectors):
        raise EmbeddingError(f"Expected {EMBEDDING_DIM}-dimension embeddings from {model}")
    return vectors


def embed_query(text: str) -> list[float]:
    return embed_texts([text])[0]
