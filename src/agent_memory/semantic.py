import hashlib
import logging
import math
from collections import defaultdict
from pathlib import Path
from threading import Lock
from typing import Protocol

from agent_memory.database import Database, Row, StorageError
from agent_memory.models import SearchInput

LOGGER = logging.getLogger(__name__)
MODEL = "intfloat/multilingual-e5-small"
REVISION = "Xenova/761b726dd34fb83930e26aab4e9ac3899aa1fa78/int8-mean-256"
MODEL_FILES = {
    "tokenizer.json": "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
    "model_int8.onnx": "4d24e2bc01a447951524466ef533e52944bf48509e6552810bcee1a2711cb02c",
}


class EmbeddingError(RuntimeError):
    """A inferência local não produziu um vetor válido."""


class Embedder(Protocol):
    model: str
    revision: str
    dimension: int

    def encode(self, text: str, *, query: bool) -> list[float]: ...


class LocalEmbedder:
    model = MODEL
    revision = REVISION
    dimension = 384

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self._lock = Lock()
        self._engine = None

    def encode(self, text: str, *, query: bool) -> list[float]:
        try:
            import numpy as np
            import onnxruntime as ort
            from tokenizers import Tokenizer

            with self._lock:
                if self._engine is None:
                    for name, expected in MODEL_FILES.items():
                        with (self.directory / name).open("rb") as artifact:
                            if hashlib.file_digest(artifact, "sha256").hexdigest() != expected:
                                raise ValueError(
                                    "O artefato não corresponde à revisão configurada."
                                )
                    tokenizer = Tokenizer.from_file(str(self.directory / "tokenizer.json"))
                    tokenizer.enable_truncation(max_length=256)
                    options = ort.SessionOptions()
                    options.intra_op_num_threads = 1
                    options.inter_op_num_threads = 1
                    session = ort.InferenceSession(
                        str(self.directory / "model_int8.onnx"),
                        options,
                        providers=["CPUExecutionProvider"],
                    )
                    self._engine = tokenizer, session
                tokenizer, session = self._engine
                encoding = tokenizer.encode(("query: " if query else "passage: ") + text)
                available = {
                    "input_ids": np.array([encoding.ids], dtype=np.int64),
                    "attention_mask": np.array([encoding.attention_mask], dtype=np.int64),
                    "token_type_ids": np.array([encoding.type_ids], dtype=np.int64),
                }
                feed = {entry.name: available[entry.name] for entry in session.get_inputs()}
                hidden = session.run(["last_hidden_state"], feed)[0][0]
                mask = available["attention_mask"][0].astype(bool)
                vector = hidden[mask].mean(axis=0)
                norm = np.linalg.norm(vector)
                if not np.isfinite(norm) or not norm:
                    raise ValueError("Norma inválida.")
                return (vector / norm).tolist()
        except Exception:
            raise EmbeddingError("Falha na inferência do modelo local.") from None


def _vector(values: list[float], dimension: int) -> str:
    if len(values) != dimension or not all(math.isfinite(v) for v in values) or not any(values):
        raise EmbeddingError("Dimensão ou valores inválidos no embedding.")
    return "[" + ",".join(str(float(value)) for value in values) + "]"


class SemanticIndex:
    def __init__(self, database: Database, embedder: Embedder) -> None:
        if not database.supports_vectors:
            raise ValueError("A busca semântica requer pgvector.")
        self.database = database
        self.embedder = embedder

    @property
    def model_key(self) -> tuple[str, str, int]:
        return self.embedder.model, self.embedder.revision, self.embedder.dimension

    def index(self, memory_id: int, title: str, content: str) -> bool:
        model, revision, dimension = self.model_key
        try:
            with self.database.connection() as connection:
                existing = connection.execute(
                    """SELECT 1 FROM memory_embeddings
                       WHERE memory_id = ? AND model = ? AND revision = ? AND dimension = ?""",
                    (memory_id, model, revision, dimension),
                ).fetchone()
            if existing is None:
                vector = _vector(
                    self.embedder.encode(f"{title}\n{content}", query=False), dimension
                )
                with self.database.connection(write=True) as connection:
                    connection.execute(
                        """INSERT INTO memory_embeddings
                           SELECT id, ?, ?, ?, CAST(? AS vector) FROM memories WHERE id = ?
                           ON CONFLICT (memory_id, model, revision) DO UPDATE SET
                               dimension = excluded.dimension, embedding = excluded.embedding""",
                        (model, revision, dimension, vector, memory_id),
                    )
        except (EmbeddingError, StorageError):
            LOGGER.warning("Embedding indisponível; a memória continua pesquisável por texto.")
            return False
        return True

    def candidates(self, request: SearchInput, limit: int) -> list[Row]:
        model, revision, dimension = self.model_key
        vector = _vector(self.embedder.encode(request.query, query=True), dimension)
        with self.database.connection() as connection:
            return connection.execute(
                """SELECT m.* FROM memory_embeddings e
                   JOIN memories m ON m.id = e.memory_id JOIN projects p ON p.id = m.project_id
                   WHERE p.slug = ? AND (CAST(? AS TEXT) IS NULL OR m.category = ?)
                     AND e.model = ? AND e.revision = ? AND e.dimension = ?
                   ORDER BY e.embedding <=> CAST(? AS vector), m.id DESC LIMIT ?""",
                (
                    request.project,
                    request.category,
                    request.category,
                    model,
                    revision,
                    dimension,
                    vector,
                    limit,
                ),
            ).fetchall()

    def reindex(self, project: str) -> tuple[int, int]:
        indexed = failed = cursor = 0
        while True:
            with self.database.connection() as connection:
                rows = connection.execute(
                    """SELECT m.id, m.title, m.content FROM memories m
                       JOIN projects p ON p.id = m.project_id
                       WHERE p.slug = ? AND m.id > ? AND NOT EXISTS (
                           SELECT 1 FROM memory_embeddings e WHERE e.memory_id = m.id
                             AND e.model = ? AND e.revision = ? AND e.dimension = ?
                       ) ORDER BY m.id LIMIT 100""",
                    (project, cursor, *self.model_key),
                ).fetchall()
            if not rows:
                return indexed, failed
            for row in rows:
                cursor = row["id"]
                if self.index(cursor, row["title"], row["content"]):
                    indexed += 1
                else:
                    failed += 1


def merge_rankings(text: list[Row], semantic: list[Row]) -> list[Row]:
    scores: dict[int, float] = defaultdict(float)
    rows: dict[int, Row] = {}
    for ranking in (text, semantic):
        for rank, row in enumerate(ranking, 1):
            key = row["id"]
            rows[key] = row
            scores[key] += 1 / (60 + rank)
    return [rows[key] for key in sorted(rows, key=lambda key: (scores[key], key), reverse=True)]
