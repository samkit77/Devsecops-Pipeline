from fastapi.testclient import TestClient
from prometheus_client.parser import text_string_to_metric_families

from app.main import app, rag


client = TestClient(app)


def test_chat_metrics(monkeypatch) -> None:
    def samples():
        return {
            (s.name, s.labels.get("outcome")): s.value
            for family in text_string_to_metric_families(client.get("/metrics").text)
            for s in family.samples
        }

    before = samples()
    monkeypatch.setattr(rag, "answer", lambda *_: "Example answer")
    assert client.post("/api/chat", json={"question": "Who?"}).status_code == 200
    assert client.post("/api/chat", json={}).status_code == 422
    after = samples()
    for key in [("lumen_chat_requests_total", "success"), ("lumen_chat_requests_total", "error"),
                ("lumen_chat_answer_seconds_count", None)]:
        assert after[key] - before[key] == 1
    assert after["lumen_chat_answer_seconds_sum", None] > before["lumen_chat_answer_seconds_sum", None]


def test_health() -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["ok"] is True


def test_home_page() -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert "Lumen RAG" in response.text


def test_upload_rejects_unsupported_file() -> None:
    response = client.post("/api/document", files={"file": ("photo.jpg", b"fake", "image/jpeg")})
    assert response.status_code == 400


def test_chat_requires_document(monkeypatch) -> None:
    def missing_document(_: str) -> list[str]:
        raise LookupError("Upload a document before asking questions.")

    monkeypatch.setattr(rag, "retrieve", missing_document)
    response = client.post("/api/chat", json={"question": "What is this?"})
    assert response.status_code == 409

