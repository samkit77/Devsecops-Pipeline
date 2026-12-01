from datetime import datetime, timezone
from unittest.mock import MagicMock

from app.config import Settings
from app.rag_service import RagService


def make_connection_factory() -> tuple[MagicMock, MagicMock]:
    connection = MagicMock()
    cursor = MagicMock()
    connection.__enter__.return_value = connection
    connection.cursor.return_value.__enter__.return_value = cursor
    return MagicMock(return_value=connection), cursor


def test_postgres_initializes_and_manages_document(monkeypatch) -> None:
    connection_factory, cursor = make_connection_factory()
    service = RagService(
        Settings(openai_embedding_dimensions=3),
        connection_factory=connection_factory,
    )
    vectors = {
        "security controls": [1.0, 0.0, 0.0],
        "release checklist": [0.0, 1.0, 0.0],
        "security question": [0.9, 0.1, 0.0],
    }
    monkeypatch.setattr(service, "_embed", lambda texts: [vectors[text] for text in texts])

    service.initialize()
    assert any("CREATE EXTENSION" in call.args[0] for call in cursor.execute.call_args_list)
    assert any("VECTOR(3)" in call.args[0] for call in cursor.execute.call_args_list)

    document = service.replace_document(
        "guide.txt",
        128,
        ["security controls", "release checklist"],
    )
    assert document.chunk_count == 2
    assert cursor.executemany.call_count == 1

    cursor.fetchone.return_value = (
        "guide.txt",
        128,
        2,
        datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    reloaded = RagService(
        Settings(openai_embedding_dimensions=3),
        connection_factory=connection_factory,
    )
    loaded_document = reloaded.get_document()
    assert loaded_document is not None
    assert loaded_document.name == "guide.txt"

    cursor.fetchall.return_value = [("security controls",), ("release checklist",)]
    monkeypatch.setattr(reloaded, "_embed", lambda texts: [vectors[text] for text in texts])
    assert reloaded.retrieve("security question")[0] == "security controls"

    reloaded.delete_document()
    assert any(
        call.args[0] == "DELETE FROM documents WHERE id = 1"
        for call in cursor.execute.call_args_list
    )


def test_retrieve_requires_document(monkeypatch) -> None:
    connection_factory, cursor = make_connection_factory()
    service = RagService(
        Settings(openai_embedding_dimensions=3),
        connection_factory=connection_factory,
    )
    monkeypatch.setattr(service, "_embed", lambda _: [[1.0, 0.0, 0.0]])
    cursor.fetchall.return_value = []

    try:
        service.retrieve("question")
    except LookupError as exc:
        assert "Upload a document" in str(exc)
    else:
        raise AssertionError("Expected retrieval without a document to fail")
