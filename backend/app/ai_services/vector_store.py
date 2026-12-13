"""Persistent, course-filtered NumPy cosine search over a local SQLite index.

SQLite stores vectors and locator metadata only. Canonical chunk text remains in
the application's main database.
"""

from collections.abc import Iterable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
import math
from pathlib import Path
import sqlite3
from typing import Any

import numpy as np


PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_VECTOR_INDEX_DIRECTORY = PROJECT_ROOT / "database" / "numpy_vectors"
DEFAULT_COLLECTION_NAME = "learning_chunks"
FETCH_BATCH_SIZE = 512
SQLITE_PARAMETER_BATCH_SIZE = 500
SQLITE_BUSY_TIMEOUT_MS = 10_000
SCHEMA_VERSION = 1


@dataclass(frozen=True, slots=True)
class VectorSearchResult:
    """A matching vector reference, with no duplicated canonical chunk text."""

    id: str
    distance: float
    metadata: dict[str, Any]


class VectorStoreService:
    """Store float32 embeddings locally and search them with exact cosine distance."""

    def __init__(
        self,
        persist_directory: str | Path = DEFAULT_VECTOR_INDEX_DIRECTORY,
        collection_name: str = DEFAULT_COLLECTION_NAME,
    ) -> None:
        if not isinstance(collection_name, str) or not collection_name.strip():
            raise ValueError("collection_name must be a non-empty string")
        self.persist_directory = Path(persist_directory)
        self.collection_name = collection_name.strip()
        self.database_path = self.persist_directory / "vectors.sqlite3"
        self._initialize_database()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.database_path,
            timeout=SQLITE_BUSY_TIMEOUT_MS / 1000,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute(f"PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_MS}")
        return connection

    def _initialize_database(self) -> None:
        self.persist_directory.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=NORMAL")
            connection.execute(
                """CREATE TABLE IF NOT EXISTS vector_store_info (
                    collection_name TEXT PRIMARY KEY,
                    schema_version INTEGER NOT NULL
                )"""
            )
            connection.execute(
                """CREATE TABLE IF NOT EXISTS vectors (
                    collection_name TEXT NOT NULL,
                    id TEXT NOT NULL,
                    course_id TEXT NOT NULL,
                    document_id TEXT NOT NULL,
                    chunk_index INTEGER NOT NULL,
                    page_start INTEGER NOT NULL,
                    page_end INTEGER NOT NULL,
                    dimension INTEGER NOT NULL CHECK (dimension > 0),
                    embedding BLOB NOT NULL,
                    PRIMARY KEY (collection_name, id),
                    FOREIGN KEY (collection_name)
                        REFERENCES vector_store_info(collection_name)
                        ON DELETE CASCADE
                )"""
            )
            connection.execute(
                """CREATE INDEX IF NOT EXISTS ix_vectors_collection_course
                   ON vectors(collection_name, course_id)"""
            )
            info = connection.execute(
                "SELECT schema_version FROM vector_store_info WHERE collection_name = ?",
                (self.collection_name,),
            ).fetchone()
            if info is None:
                connection.execute(
                    "INSERT INTO vector_store_info(collection_name, schema_version) VALUES (?, ?)",
                    (self.collection_name, SCHEMA_VERSION),
                )
            elif info["schema_version"] != SCHEMA_VERSION:
                raise RuntimeError("Unsupported vector index schema version")

    def add_chunks(
        self,
        ids: Sequence[str],
        embeddings: Sequence[Sequence[float]],
        metadatas: Sequence[Mapping[str, Any]],
    ) -> int:
        """Atomically insert or update a batch of vectors and validated metadata."""
        if isinstance(ids, (str, bytes)) or isinstance(embeddings, (str, bytes)):
            raise TypeError("ids and embeddings must be sequences, not strings")
        if isinstance(metadatas, (str, bytes)):
            raise TypeError("metadatas must be a sequence of mappings")

        lengths = (len(ids), len(embeddings), len(metadatas))
        if lengths == (0, 0, 0):
            return 0
        if len(set(lengths)) != 1:
            raise ValueError("ids, embeddings, and metadatas must have equal lengths")

        clean_ids = [self._validate_id(value, index) for index, value in enumerate(ids)]
        if len(set(clean_ids)) != len(clean_ids):
            raise ValueError("ids must be unique within a batch")
        clean_embeddings = [
            self._validate_embedding(vector, position=f"embeddings[{index}]")
            for index, vector in enumerate(embeddings)
        ]
        dimensions = {len(vector) for vector in clean_embeddings}
        if len(dimensions) != 1:
            raise ValueError("all embeddings in a batch must have the same dimension")
        dimension = dimensions.pop()
        clean_metadatas = [
            self._validate_metadata(value, index) for index, value in enumerate(metadatas)
        ]
        encoded_embeddings = [self._encode_embedding(vector) for vector in clean_embeddings]

        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT DISTINCT dimension FROM vectors WHERE collection_name = ?",
                (self.collection_name,),
            ).fetchall()
            if existing and any(row["dimension"] != dimension for row in existing):
                raise ValueError("embedding dimension does not match the existing vector index")
            connection.executemany(
                """INSERT INTO vectors (
                    collection_name, id, course_id, document_id, chunk_index,
                    page_start, page_end, dimension, embedding
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(collection_name, id) DO UPDATE SET
                    course_id = excluded.course_id,
                    document_id = excluded.document_id,
                    chunk_index = excluded.chunk_index,
                    page_start = excluded.page_start,
                    page_end = excluded.page_end,
                    dimension = excluded.dimension,
                    embedding = excluded.embedding""",
                [
                    (
                        self.collection_name,
                        vector_id,
                        metadata["course_id"],
                        metadata["document_id"],
                        metadata["chunk_index"],
                        metadata["page_start"],
                        metadata["page_end"],
                        dimension,
                        sqlite3.Binary(encoded),
                    )
                    for vector_id, metadata, encoded in zip(
                        clean_ids, clean_metadatas, encoded_embeddings, strict=True
                    )
                ],
            )
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
        return len(clean_ids)

    def delete_chunks(self, ids: Sequence[str]) -> int:
        """Delete vectors by stable ID; deleting a missing ID is an idempotent no-op."""
        if isinstance(ids, (str, bytes)):
            raise TypeError("ids must be a sequence of strings, not a string")
        if not ids:
            return 0
        clean_ids = [self._validate_id(value, index) for index, value in enumerate(ids)]
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            for start in range(0, len(clean_ids), SQLITE_PARAMETER_BATCH_SIZE):
                batch = clean_ids[start : start + SQLITE_PARAMETER_BATCH_SIZE]
                placeholders = ",".join("?" for _ in batch)
                connection.execute(
                    f"DELETE FROM vectors WHERE collection_name = ? AND id IN ({placeholders})",
                    [self.collection_name, *batch],
                )
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
        return len(clean_ids)

    def delete_document_chunks(self, *, document_id: str, course_id: str) -> int:
        """Atomically delete vectors belonging to exactly one document and course."""
        clean_document_id = self._validate_id(document_id, 0, field_name="document_id")
        clean_course_id = self._validate_id(course_id, 0, field_name="course_id")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                "DELETE FROM vectors WHERE collection_name = ? AND document_id = ? AND course_id = ?",
                (self.collection_name, clean_document_id, clean_course_id),
            )
            deleted = cursor.rowcount
            connection.commit()
            return deleted
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def count_course_chunks(self, course_id: str) -> int:
        """Return the number of indexed vectors belonging to one course."""
        clean_course_id = self._validate_id(course_id, 0, field_name="course_id")
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT COUNT(*) AS vector_count FROM vectors WHERE collection_name = ? AND course_id = ?",
                (self.collection_name, clean_course_id),
            ).fetchone()
            return int(row["vector_count"])
        finally:
            connection.close()

    def reconcile_ids(self, canonical_ids: Iterable[str]) -> int:
        """Remove index rows absent from a complete canonical ID stream.

        Call only after a full rebuild has successfully upserted every canonical
        record. The provided IDs are staged in a temporary table so the full
        expected-ID set does not need to be held in Python memory.
        """
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "CREATE TEMP TABLE expected_vector_ids (id TEXT PRIMARY KEY) WITHOUT ROWID"
            )
            for value in canonical_ids:
                clean_id = self._validate_id(value, 0)
                connection.execute(
                    "INSERT OR IGNORE INTO expected_vector_ids(id) VALUES (?)", (clean_id,)
                )
            cursor = connection.execute(
                """DELETE FROM vectors
                   WHERE collection_name = ?
                     AND id NOT IN (SELECT id FROM expected_vector_ids)""",
                (self.collection_name,),
            )
            deleted = cursor.rowcount
            connection.commit()
            return deleted
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def search(
        self,
        query_embedding: Sequence[float],
        *,
        course_id: str,
        document_ids: Sequence[str] | None = None,
        n_results: int = 5,
    ) -> list[VectorSearchResult]:
        """Search one course, optionally limiting candidates to selected documents."""
        query = self._validate_embedding(query_embedding, position="query_embedding")
        clean_course_id = self._validate_id(course_id, 0, field_name="course_id")
        if isinstance(n_results, bool) or not isinstance(n_results, int):
            raise TypeError("n_results must be an integer")
        if n_results < 1:
            raise ValueError("n_results must be at least 1")

        allowed_document_ids = None
        if document_ids is not None:
            if isinstance(document_ids, (str, bytes)) or not isinstance(document_ids, Sequence):
                raise TypeError("document_ids must be a sequence of strings")
            allowed_document_ids = {
                self._validate_id(value, index, field_name="document_id")
                for index, value in enumerate(document_ids)
            }
            if not allowed_document_ids:
                return []

        query_array = np.asarray(query, dtype="<f4")
        if not np.isfinite(query_array).all() or not np.any(query_array):
            raise ValueError("query_embedding cannot be represented as a finite non-zero float32 vector")
        query_norm = float(np.linalg.norm(query_array.astype(np.float64)))
        if not math.isfinite(query_norm) or query_norm == 0:
            raise ValueError("query_embedding cannot be represented as a finite non-zero float32 vector")

        best: list[tuple[float, str, dict[str, Any]]] = []
        connection = self._connect()
        try:
            cursor = connection.execute(
                """SELECT id, course_id, document_id, chunk_index, page_start,
                          page_end, dimension, embedding
                   FROM vectors
                   WHERE collection_name = ? AND course_id = ?
                   ORDER BY id""",
                (self.collection_name, clean_course_id),
            )
            while rows := cursor.fetchmany(FETCH_BATCH_SIZE):
                vectors = []
                metadata_batch = []
                ids_batch = []
                for row in rows:
                    # Apply the source filter before decoding, scoring, and
                    # retaining top-k results so other PDFs cannot displace
                    # candidates from the selected documents.
                    if allowed_document_ids is not None and row["document_id"] not in allowed_document_ids:
                        continue
                    stored = self._decode_embedding(row["embedding"], row["dimension"])
                    if len(stored) != len(query_array):
                        raise ValueError("query embedding dimension does not match the stored vector index")
                    ids_batch.append(row["id"])
                    vectors.append(stored)
                    metadata_batch.append(
                        self._validate_metadata(
                            {
                                "course_id": row["course_id"],
                                "document_id": row["document_id"],
                                "chunk_index": row["chunk_index"],
                                "page_start": row["page_start"],
                                "page_end": row["page_end"],
                            },
                            0,
                        )
                    )
                if not vectors:
                    continue
                matrix = np.stack(vectors)
                calculation_matrix = matrix.astype(np.float64)
                calculation_query = query_array.astype(np.float64)
                norms = np.linalg.norm(calculation_matrix, axis=1)
                if (
                    not np.isfinite(matrix).all()
                    or not np.isfinite(norms).all()
                    or np.any(norms == 0)
                ):
                    raise RuntimeError("Stored vector index contains an invalid embedding")
                similarities = (calculation_matrix @ calculation_query) / (norms * query_norm)
                similarities = np.clip(similarities, -1.0, 1.0)
                distances = 1.0 - similarities
                best.extend(
                    (float(distance), vector_id, metadata)
                    for distance, vector_id, metadata in zip(
                        distances, ids_batch, metadata_batch, strict=True
                    )
                )
                best.sort(key=lambda item: (item[0], item[1]))
                del best[n_results:]
        finally:
            connection.close()

        return [
            VectorSearchResult(id=vector_id, distance=distance, metadata=metadata)
            for distance, vector_id, metadata in best
        ]

    @staticmethod
    def _validate_id(value: Any, index: int, *, field_name: str = "id") -> str:
        if not isinstance(value, str):
            raise TypeError(f"{field_name} at position {index} must be a string")
        if not value.strip():
            raise ValueError(f"{field_name} at position {index} must not be empty")
        return value.strip()

    @staticmethod
    def _validate_embedding(vector: Sequence[float], *, position: str) -> list[float]:
        if isinstance(vector, (str, bytes)) or not isinstance(vector, Sequence):
            raise TypeError(f"{position} must be a sequence of numbers")
        if not vector:
            raise ValueError(f"{position} must not be empty")
        clean: list[float] = []
        for index, value in enumerate(vector):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise TypeError(f"{position}[{index}] must be a number")
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(f"{position}[{index}] must be finite")
            clean.append(number)
        array = np.asarray(clean, dtype="<f4")
        if not np.isfinite(array).all():
            raise ValueError(f"{position} cannot be represented as finite float32 values")
        if not np.any(array):
            raise ValueError(f"{position} must not be an all-zero float32 vector")
        return clean

    @staticmethod
    def _encode_embedding(vector: Sequence[float]) -> bytes:
        return np.asarray(vector, dtype="<f4").tobytes(order="C")

    @staticmethod
    def _decode_embedding(blob: bytes, dimension: int) -> np.ndarray:
        if not isinstance(dimension, int) or dimension < 1:
            raise RuntimeError("Stored vector index contains an invalid embedding dimension")
        if not isinstance(blob, bytes) or len(blob) != dimension * 4:
            raise RuntimeError("Stored vector index contains an invalid float32 vector format")
        vector = np.frombuffer(blob, dtype="<f4")
        if not np.isfinite(vector).all() or not np.any(vector):
            raise RuntimeError("Stored vector index contains a non-finite or zero embedding")
        return vector

    @classmethod
    def _validate_metadata(cls, value: Mapping[str, Any], index: int) -> dict[str, Any]:
        if not isinstance(value, Mapping):
            raise TypeError(f"metadatas[{index}] must be a mapping")
        metadata = dict(value)
        required = ("course_id", "document_id", "chunk_index", "page_start", "page_end")
        missing = [key for key in required if key not in metadata]
        if missing:
            raise ValueError(f"metadatas[{index}] is missing required fields: {', '.join(missing)}")
        unexpected = set(metadata) - set(required)
        if unexpected:
            raise ValueError(
                f"metadatas[{index}] has unsupported fields: {', '.join(sorted(map(str, unexpected)))}"
            )
        for key in ("course_id", "document_id"):
            metadata[key] = cls._validate_id(metadata[key], index, field_name=key)
        for key in ("chunk_index", "page_start", "page_end"):
            number = metadata[key]
            if isinstance(number, bool) or not isinstance(number, int):
                raise TypeError(f"metadatas[{index}][{key}] must be an integer")
            if number < 0 or (key in ("page_start", "page_end") and number < 1):
                raise ValueError(f"metadatas[{index}][{key}] is out of range")
        if metadata["page_end"] < metadata["page_start"]:
            raise ValueError(f"metadatas[{index}][page_end] must be >= page_start")
        if "text" in metadata:
            raise ValueError("chunk text must stay in SQLite and must not be stored in the vector index")
        return metadata
