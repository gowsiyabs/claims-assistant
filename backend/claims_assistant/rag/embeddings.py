"""The embedding model: BAAI/bge-small-en-v1.5 through fastembed.

Free, runs on the CPU (ONNX, no PyTorch), 384 numbers per text, reads up to
512 tokens. The model is downloaded once (about 70 MB) to
EMBEDDING_CACHE_DIR and loaded on first use, so the API starts fast and
tests never load it.

Every stored chunk records the model that embedded it. Vectors from two
models don't live in the same space, so comparing a question embedded by one
with chunks embedded by another gives nonsense with no error. When the model
changes, the ingest re-embeds the whole corpus.
"""

from __future__ import annotations

import threading
from typing import Protocol

from claims_assistant.config import get_embedding_cache_dir

EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"
EMBEDDING_DIM = 384
MODEL_MAX_TOKENS = 512

# bge models are trained to match a question written this way against plain
# passages. Passages get no prefix.
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


class Embedder(Protocol):
    model_name: str
    dim: int

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...
    def embed_query(self, text: str) -> list[float]: ...
    def count_tokens(self, text: str) -> int: ...


class FastEmbedder:
    model_name = EMBEDDING_MODEL
    dim = EMBEDDING_DIM

    def __init__(self) -> None:
        self._model = None
        self._tokenizer = None
        self._lock = threading.Lock()

    def _load(self):
        with self._lock:
            if self._model is None:
                from fastembed import TextEmbedding
                from tokenizers import Tokenizer

                cache = get_embedding_cache_dir()
                cache.mkdir(parents=True, exist_ok=True)
                model = TextEmbedding(EMBEDDING_MODEL, cache_dir=str(cache))
                # The model's own tokenizer cuts at 512 tokens, so it can't tell
                # us how long a text really is. Count with an uncut copy.
                tokenizer = Tokenizer.from_str(model.model.tokenizer.to_str())
                tokenizer.no_truncation()
                tokenizer.no_padding()
                self._tokenizer = tokenizer
                self._model = model
        return self._model

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [v.tolist() for v in self._load().embed(texts, batch_size=32)]

    def embed_query(self, text: str) -> list[float]:
        return next(iter(self._load().embed([QUERY_PREFIX + text]))).tolist()

    def count_tokens(self, text: str) -> int:
        """Tokens the model sees, including its start and end markers."""
        self._load()
        return len(self._tokenizer.encode(text).ids)


_embedder: Embedder | None = None


def get_embedder() -> Embedder:
    global _embedder
    if _embedder is None:
        _embedder = FastEmbedder()
    return _embedder


def set_embedder(embedder: Embedder | None) -> None:
    """Swap the model (tests use a small fake)."""
    global _embedder
    _embedder = embedder
