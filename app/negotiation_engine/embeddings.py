"""Embedding helpers for generation, validation, and serialization."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass

import httpx

EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "voyage-3-large")
EMBEDDING_DIM = int(os.getenv("EMBEDDING_DIM", "1024"))


@dataclass
class EmbeddingDimensionError(ValueError):
    expected_dim: int
    actual_dim: int
    model: str
    context: str

    def __str__(self) -> str:
        return (
            f"embedding_dimension_mismatch context={self.context} model={self.model} "
            f"expected={self.expected_dim} actual={self.actual_dim}"
        )


def embedding_headers() -> dict[str, str]:
    # Voyage AI runs its own API at api.voyageai.com — separate from Anthropic's
    # LLM API. It requires a VOYAGE_API_KEY, not the Anthropic key.
    api_key = os.getenv("VOYAGE_API_KEY")
    if not api_key:
        raise RuntimeError("VOYAGE_API_KEY is required to generate embeddings")
    return {
        "Authorization": f"Bearer {api_key}",
        "content-type": "application/json",
    }


def embed_text(text_value: str, *, model: str = EMBEDDING_MODEL) -> list[float]:
    # Retry up to 4 times on 429 with exponential backoff (2s, 4s, 8s, 16s).
    # Voyage AI free tier is rate-limited; backoff keeps the seed script safe.
    max_retries = 4
    delay = 2.0
    last_exc: Exception | None = None

    for attempt in range(max_retries + 1):
        try:
            with httpx.Client(timeout=30.0) as client:
                response = client.post(
                    "https://api.voyageai.com/v1/embeddings",
                    headers=embedding_headers(),
                    json={"model": model, "input": [text_value]},
                )
                if response.status_code == 429:
                    if attempt < max_retries:
                        time.sleep(delay)
                        delay *= 2
                        continue
                    response.raise_for_status()
                response.raise_for_status()
                payload = response.json()

            # Voyage AI response: {"data": [{"embedding": [...], "index": 0}], ...}
            try:
                vector = payload["data"][0]["embedding"]
            except (KeyError, IndexError) as exc:
                raise RuntimeError(f"Unexpected embedding response format: {payload}") from exc

            validate_embedding_dim(vector, context="embed_text", model=model)
            return vector

        except httpx.HTTPStatusError as exc:
            last_exc = exc
            if exc.response.status_code != 429 or attempt >= max_retries:
                raise

    raise last_exc  # type: ignore[misc]


def validate_embedding_dim(vector: list[float], *, expected_dim: int = EMBEDDING_DIM, context: str, model: str = EMBEDDING_MODEL) -> None:
    actual_dim = 0 if vector is None else len(vector)
    if actual_dim != expected_dim:
        raise EmbeddingDimensionError(expected_dim=expected_dim, actual_dim=actual_dim, model=model, context=context)


def vector_literal(vector: list[float]) -> str:
    validate_embedding_dim(vector, context="vector_literal")
    return "[" + ",".join(f"{value:.8f}" for value in vector) + "]"
