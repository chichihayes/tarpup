from __future__ import annotations

from app.negotiation_engine.embeddings import validate_embedding_dim
from app.negotiation_engine.tools.builtin.search_tools import _optional_vector_from_profile, _vector_from_profile


class AmbiguousTruthArray:
    def __init__(self, values: list[float]):
        self._values = values

    def __bool__(self) -> bool:
        raise ValueError("The truth value of an array with more than one element is ambiguous. Use a.any() or a.all()")

    def __iter__(self):
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)


def test_vector_from_profile_accepts_array_like_without_truthiness_check(monkeypatch):
    monkeypatch.setattr("app.negotiation_engine.tools.builtin.search_tools.EMBEDDING_DIM", 3)
    profile = {"query_embedding": AmbiguousTruthArray([0.1, 0.2, 0.3])}

    vector = _vector_from_profile(profile, "query_embedding")

    assert vector == [0.1, 0.2, 0.3]


def test_optional_vector_from_profile_accepts_array_like_without_truthiness_check(monkeypatch):
    monkeypatch.setattr("app.negotiation_engine.tools.builtin.search_tools.EMBEDDING_DIM", 3)
    profile = {"query_activity_embedding": AmbiguousTruthArray([0.4, 0.5, 0.6])}

    vector = _optional_vector_from_profile(profile, "query_activity_embedding")

    assert vector == [0.4, 0.5, 0.6]


def test_validate_embedding_dim_accepts_array_like_without_truthiness_check(monkeypatch):
    monkeypatch.setattr("app.negotiation_engine.embeddings.EMBEDDING_DIM", 3)

    validate_embedding_dim(AmbiguousTruthArray([0.7, 0.8, 0.9]), expected_dim=3, context="test")
