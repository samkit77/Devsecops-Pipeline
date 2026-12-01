from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import datetime, timezone
from typing import Any

import psycopg
from openai import OpenAI

from app.config import Settings
from app.models import ChatMessage, DocumentInfo


SYSTEM_PROMPT = """You are a concise document assistant. Answer only from the supplied document context.
If the context does not contain the answer, say: "I couldn't find that in the document."
Do not invent details or use outside knowledge. Use short paragraphs and bullets when useful."""

ConnectionFactory = Callable[[], AbstractContextManager[Any]]


class RagService:
    def __init__(
        self,
        settings: Settings,
        connection_factory: ConnectionFactory | None = None,
    ):
        self.settings = settings
        self._connection_factory = connection_factory
        self._client: OpenAI | None = None

    @property
    def client(self) -> OpenAI:
        if not self.settings.openai_api_key:
            raise RuntimeError("OPENAI_API_KEY is not configured.")
        if self._client is None:
            self._client = OpenAI(api_key=self.settings.openai_api_key)
        return self._client

    def _connect(self) -> AbstractContextManager[Any]:
        if self._connection_factory is not None:
            return self._connection_factory()
        if not self.settings.database_url:
            raise RuntimeError("DATABASE_URL is not configured.")
        try:
            return psycopg.connect(self.settings.database_url, connect_timeout=10)
        except psycopg.Error as exc:
            raise RuntimeError("Could not connect to PostgreSQL.") from exc

    def initialize(self) -> None:
        dimensions = self.settings.openai_embedding_dimensions
        try:
            with self._connect() as connection, connection.cursor() as cursor:
                cursor.execute("CREATE EXTENSION IF NOT EXISTS vector")
                cursor.execute(
                    """
                    CREATE TABLE IF NOT EXISTS documents (
                        id SMALLINT PRIMARY KEY CHECK (id = 1),
                        name TEXT NOT NULL,
                        size_bytes INTEGER NOT NULL,
                        chunk_count INTEGER NOT NULL,
                        uploaded_at TIMESTAMPTZ NOT NULL
                    )
                    """
                )
                cursor.execute(
                    f"""
                    CREATE TABLE IF NOT EXISTS chunks (
                        id BIGSERIAL PRIMARY KEY,
                        document_id SMALLINT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                        chunk_index INTEGER NOT NULL,
                        content TEXT NOT NULL,
                        embedding VECTOR({dimensions}) NOT NULL,
                        UNIQUE (document_id, chunk_index)
                    )
                    """
                )
        except psycopg.Error as exc:
            raise RuntimeError("Could not initialize PostgreSQL storage.") from exc

    def get_document(self) -> DocumentInfo | None:
        try:
            with self._connect() as connection, connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT name, size_bytes, chunk_count, uploaded_at
                    FROM documents
                    WHERE id = 1
                    """
                )
                row = cursor.fetchone()
        except psycopg.Error as exc:
            raise RuntimeError("Could not read the document from PostgreSQL.") from exc

        if row is None:
            return None
        uploaded_at = row[3].isoformat() if hasattr(row[3], "isoformat") else str(row[3])
        return DocumentInfo(
            name=row[0],
            size=row[1],
            chunk_count=row[2],
            uploaded_at=uploaded_at,
        )

    def _embed(self, texts: list[str]) -> list[list[float]]:
        response = self.client.embeddings.create(
            model=self.settings.openai_embedding_model,
            input=texts,
            dimensions=self.settings.openai_embedding_dimensions,
        )
        return [item.embedding for item in response.data]

    def _vector_literal(self, vector: list[float]) -> str:
        if len(vector) != self.settings.openai_embedding_dimensions:
            raise RuntimeError("OpenAI returned an unexpected embedding dimension.")
        return "[" + ",".join(str(float(value)) for value in vector) + "]"

    def replace_document(self, name: str, size: int, chunks: list[str]) -> DocumentInfo:
        vectors = self._embed(chunks)
        if len(vectors) != len(chunks):
            raise RuntimeError("OpenAI returned an unexpected number of embeddings.")
        uploaded_at = datetime.now(timezone.utc)
        document = DocumentInfo(
            name=name,
            size=size,
            chunk_count=len(chunks),
            uploaded_at=uploaded_at.isoformat(),
        )

        try:
            with self._connect() as connection, connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO documents (id, name, size_bytes, chunk_count, uploaded_at)
                    VALUES (1, %s, %s, %s, %s)
                    ON CONFLICT (id) DO UPDATE SET
                        name = EXCLUDED.name,
                        size_bytes = EXCLUDED.size_bytes,
                        chunk_count = EXCLUDED.chunk_count,
                        uploaded_at = EXCLUDED.uploaded_at
                    """,
                    (name, size, len(chunks), uploaded_at),
                )
                cursor.execute("DELETE FROM chunks WHERE document_id = 1")
                cursor.executemany(
                    """
                    INSERT INTO chunks (document_id, chunk_index, content, embedding)
                    VALUES (1, %s, %s, %s::vector)
                    """,
                    [
                        (index, chunk, self._vector_literal(vector))
                        for index, (chunk, vector) in enumerate(zip(chunks, vectors))
                    ],
                )
        except psycopg.Error as exc:
            raise RuntimeError("Could not store the document in PostgreSQL.") from exc
        return document

    def delete_document(self) -> None:
        try:
            with self._connect() as connection, connection.cursor() as cursor:
                cursor.execute("DELETE FROM documents WHERE id = 1")
        except psycopg.Error as exc:
            raise RuntimeError("Could not delete the document from PostgreSQL.") from exc

    def retrieve(self, question: str) -> list[str]:
        query_vector = self._vector_literal(self._embed([question])[0])
        try:
            with self._connect() as connection, connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT content
                    FROM chunks
                    WHERE document_id = 1
                    ORDER BY embedding <=> %s::vector
                    LIMIT %s
                    """,
                    (query_vector, self.settings.top_k),
                )
                rows = cursor.fetchall()
        except psycopg.Error as exc:
            raise RuntimeError("Could not search PostgreSQL.") from exc

        if not rows:
            raise LookupError("Upload a document before asking questions.")
        return [row[0] for row in rows]

    def answer(self, question: str, history: list[ChatMessage]) -> str:
        contexts = self.retrieve(question)
        context_text = "\n\n---\n\n".join(contexts)
        messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
        messages.extend(
            {"role": message.role, "content": message.content}
            for message in history[-8:]
        )
        messages.append(
            {
                "role": "user",
                "content": f"Document context:\n{context_text}\n\nQuestion: {question}",
            }
        )
        response = self.client.chat.completions.create(
            model=self.settings.openai_chat_model,
            messages=messages,
            temperature=0.1,
        )
        return response.choices[0].message.content or "I couldn't find that in the document."
