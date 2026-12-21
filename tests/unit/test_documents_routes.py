"""Tests for the document-file-serving endpoint: visibility rules and path
resolution (CLI-ingested legacy docs store a path relative to the repo
root; web uploads store an absolute one — both must resolve correctly
regardless of the server process's cwd)."""

import pytest
from fastapi.testclient import TestClient

from src.core.config import settings
from src.indexing.metadata_store import MetadataStore


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "metadata_db_path", tmp_path / "test_metadata.db")
    monkeypatch.setattr(settings, "secret_key", "test-secret-key-not-a-real-fernet-key")

    import src.core.db as db_module
    monkeypatch.setattr(db_module, "_engine", None)
    monkeypatch.setattr(db_module, "_SessionLocal", None)

    from src.api.main import create_app

    app = create_app()
    with TestClient(app) as c:
        c.post("/api/auth/signup", json={"email": "owner@example.com", "password": "correcthorse123"})
        yield c


def _metadata_store():
    return MetadataStore(settings.full_metadata_db_path)


def test_owner_can_fetch_their_own_document(client, tmp_path):
    me = client.get("/api/auth/me").json()
    pdf_path = tmp_path / "mine.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 fake content")
    _metadata_store().add_document(
        "docA",
        {"file_name": "mine.pdf", "file_path": str(pdf_path), "page_count": 1, "owner_user_id": me["id"]},
    )

    r = client.get("/api/documents/docA/file")

    assert r.status_code == 200
    assert r.content == b"%PDF-1.4 fake content"
    assert r.headers["content-type"] == "application/pdf"
    assert "inline" in r.headers["content-disposition"]


def test_legacy_document_with_no_owner_is_visible_to_anyone(client, tmp_path, monkeypatch):
    """Mirrors how rag ingest stores file_path: relative to the repo root,
    not absolute — must still resolve correctly."""
    fake_root = tmp_path / "repo"
    (fake_root / "soc").mkdir(parents=True)
    (fake_root / "soc" / "legacy.pdf").write_bytes(b"%PDF legacy content")
    monkeypatch.setattr(settings, "project_root", fake_root)

    _metadata_store().add_document(
        "legacy", {"file_name": "legacy.pdf", "file_path": "soc/legacy.pdf", "page_count": 1}
    )
    r = client.get("/api/documents/legacy/file")

    assert r.status_code == 200
    assert r.content == b"%PDF legacy content"


def test_another_users_private_document_returns_404(client, tmp_path):
    pdf_path = tmp_path / "theirs.pdf"
    pdf_path.write_bytes(b"%PDF theirs")
    _metadata_store().add_document(
        "theirs", {"file_name": "theirs.pdf", "file_path": str(pdf_path), "page_count": 1, "owner_user_id": "u2"}
    )

    r = client.get("/api/documents/theirs/file")

    assert r.status_code == 404


def test_nonexistent_document_returns_404(client):
    r = client.get("/api/documents/does-not-exist/file")

    assert r.status_code == 404


def test_document_missing_from_disk_returns_404(client):
    _metadata_store().add_document(
        "gone", {"file_name": "gone.pdf", "file_path": "/nonexistent/gone.pdf", "page_count": 1}
    )

    r = client.get("/api/documents/gone/file")

    assert r.status_code == 404


def _wait_for_job(client, path, status):
    import time
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        jobs = client.get(path).json()
        if jobs and jobs[0]["status"] == status:
            return jobs[0]
        time.sleep(0.03)
    pytest.fail(f"Expected {status}, got {jobs}")


def test_indexing_queue_progress_retry_and_source_visibility(client, tmp_path, monkeypatch):
    from threading import Event
    from src.api.services import indexing_jobs
    from src.document_processing.ingestion_service import IngestionResult

    monkeypatch.setattr(settings, "data_path", tmp_path)
    chat, other = [client.post("/api/chats", json={}).json()["id"] for _ in range(2)]
    path = f"/api/chats/{chat}/indexing-jobs"
    store = _metadata_store()
    store.add_document("legacy", {"file_name": "library.pdf", "file_path": "/library.pdf"})
    store.add_document("hidden", {"file_name": "private.pdf", "file_path": "/private.pdf", "owner_user_id": "other"})
    waiting, release = Event(), Event()
    attempts = []

    def ingest(path, on_progress, owner_user_id, is_shared):
        assert path.read_bytes() == b"test pdf"
        assert not is_shared
        attempts.append(path)
        on_progress("Generating embeddings")
        if len(attempts) == 1:
            waiting.set()
            assert release.wait(4)
            return IngestionResult("", "map.pdf", False, error="Model unavailable")
        store.add_document("map", {"file_name": "map.pdf", "file_path": str(path), "owner_user_id": owner_user_id})
        return IngestionResult("map", "map.pdf", True, chunks=1)

    monkeypatch.setattr(indexing_jobs, "ingest_pdf", ingest)
    response = client.post(path + "?share=true", files={"file": ("map.pdf", b"test pdf", "application/pdf")})
    try:
        assert response.status_code == 202
        assert waiting.wait(2)
        running = client.get(path).json()[0]
        assert running["stage"] == "Generating embeddings"
        assert running["status"] == "running"
        scope = client.get("/api/document-scope", params={"chat_id": chat}).json()
        assert [d["doc_id"] for d in scope["documents"]] == ["legacy"]
    finally:
        release.set()
    job = _wait_for_job(client, path, "failed")
    assert job["stage"] == "Model unavailable"
    assert client.post(path + "/" + job["id"] + "/retry").status_code == 202
    _wait_for_job(client, path, "ready")
    assert attempts[0] == attempts[1]
    scope = client.get("/api/document-scope", params={"chat_id": chat}).json()
    assert scope["mode"] == "attached"
    assert [d["doc_id"] for d in scope["documents"]] == ["map"]
    scope = client.get("/api/document-scope", params={"chat_id": other}).json()
    assert scope["mode"] == "library"
    assert {d["doc_id"] for d in scope["documents"]} == {"map", "legacy"}
    assert client.post(path + "/" + job["id"] + "/retry").status_code == 409
    client.post("/api/auth/logout")
    client.post("/api/auth/signup", json={"email": "reader@example.com", "password": "another-password"})
    assert client.get(path).status_code == 404
    assert client.get("/api/document-scope", params={"chat_id": chat}).status_code == 404
    assert [d["doc_id"] for d in client.get("/api/document-scope").json()["documents"]] == ["legacy"]


def test_worker_recovers_interrupted_upload_after_restart(client, tmp_path, monkeypatch):
    from src.api.services import indexing_jobs
    from src.chat.models import IndexingJob
    from src.core.db import new_session
    from src.document_processing.ingestion_service import IngestionResult

    chat = client.post("/api/chats", json={}).json()["id"]
    with new_session() as db:
        db.add(IndexingJob(id="interrupted", chat_id=chat, file_name="maps.pdf",
                           path=str(tmp_path / "maps.pdf"), status="running", stage="Parsing PDF"))
        db.commit()
    monkeypatch.setattr(indexing_jobs, "ingest_pdf",
                        lambda *args, **kwargs: IngestionResult("", "maps.pdf", False, error="Cannot read PDF"))
    queue = indexing_jobs.IndexingQueue()
    try:
        job = _wait_for_job(client, f"/api/chats/{chat}/indexing-jobs", "failed")
        assert job["id"] == "interrupted"
        assert job["stage"] == "Cannot read PDF"
    finally:
        queue.close()
