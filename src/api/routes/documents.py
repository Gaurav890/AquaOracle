"""Per-chat document upload/listing, the user's global document list, and
the shared-knowledge-base toggle.
"""

import re
import shutil
import uuid
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from src.api.deps import get_current_user, get_db
from src.api.routes.chats import _get_owned_chat
from src.auth.models import User
from src.chat.models import ChatDocument, IndexingJob
from src.chat.scoping import resolve_scope
from src.core.config import settings
from src.document_processing.ingestion_service import ingest_pdf
from src.indexing.metadata_store import MetadataStore

router = APIRouter(prefix="/api", tags=["documents"])


class DocumentOut(BaseModel):
    doc_id: str
    title: Optional[str] = None
    file_name: Optional[str] = None
    organization: Optional[str] = None
    year: Optional[int] = None
    page_count: int = 0
    chunk_count: int = 0
    is_shared: bool = False


def _doc_to_out(doc: dict) -> DocumentOut:
    return DocumentOut(
        doc_id=doc.get("doc_id", ""),
        title=doc.get("title") or doc.get("file_name"),
        file_name=doc.get("file_name"),
        organization=doc.get("organization"),
        year=doc.get("year"),
        page_count=doc.get("page_count") or 0,
        chunk_count=doc.get("chunk_count") or 0,
        is_shared=bool(doc.get("is_shared")),
    )


_SAFE_FILENAME_RE = re.compile(r"[^\w.\- ]")


def _resolve_file_path(file_path: str) -> Path:
    """documents.file_path is absolute for web uploads but relative (to the
    repo root, from `rag ingest`'s cwd at ingestion time) for CLI-ingested
    legacy docs — resolve against project_root so this doesn't depend on
    the server process's own cwd."""
    p = Path(file_path)
    return p if p.is_absolute() else settings.project_root / p


def _save_upload(file: UploadFile, user_id: str) -> Path:
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Only PDF files are supported")

    upload_dir = settings.full_data_path / "uploads" / user_id
    upload_dir.mkdir(parents=True, exist_ok=True)
    safe_name = _SAFE_FILENAME_RE.sub("_", file.filename)
    dest_path = upload_dir / f"{uuid.uuid4().hex}_{safe_name}"

    try:
        with dest_path.open("xb") as dest:
            shutil.copyfileobj(file.file, dest, length=1024 * 1024)
    except Exception:
        dest_path.unlink(missing_ok=True)
        raise
    return dest_path


@router.post("/chats/{chat_id}/documents", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
def upload_chat_document(
    chat_id: str,
    file: UploadFile = File(...),
    share: bool = False,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    chat = _get_owned_chat(db, chat_id, user)

    dest_path = _save_upload(file, user.id)
    result = ingest_pdf(dest_path, owner_user_id=user.id, is_shared=share)
    if not result.success:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=result.error)

    db.add(ChatDocument(chat_id=chat.id, doc_id=result.doc_id))
    db.commit()

    metadata_store = MetadataStore(settings.full_metadata_db_path)
    doc = metadata_store.get_document(result.doc_id)
    return _doc_to_out(doc or {"doc_id": result.doc_id, "file_name": result.file_name})


class JobOut(BaseModel):
    id: str
    file_name: str
    status: str
    stage: str
    doc_id: Optional[str] = None


@router.post("/chats/{chat_id}/indexing-jobs", response_model=JobOut, status_code=202)
def queue_upload(chat_id: str, request: Request, file: UploadFile = File(...), share: bool = False,
                 db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _get_owned_chat(db, chat_id, user)
    path = _save_upload(file, user.id)
    job = IndexingJob(id=uuid.uuid4().hex, chat_id=chat_id, file_name=Path(file.filename).name,
                      path=str(path), share=share)
    db.add(job)
    try:
        db.commit()
    except Exception:
        path.unlink(missing_ok=True)
        raise
    request.app.state.indexing.submit(job.id)
    return job


@router.get("/chats/{chat_id}/indexing-jobs", response_model=List[JobOut])
def list_jobs(chat_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _get_owned_chat(db, chat_id, user)
    return db.query(IndexingJob).filter_by(chat_id=chat_id).order_by(IndexingJob.created_at.desc()).all()


@router.post("/chats/{chat_id}/indexing-jobs/{job_id}/retry", status_code=202)
def retry_upload(chat_id: str, job_id: str, request: Request,
                 db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _get_owned_chat(db, chat_id, user)
    jobs = db.query(IndexingJob).filter_by(chat_id=chat_id, id=job_id)
    if not jobs.first():
        raise HTTPException(status_code=404, detail="Job not found")
    if not jobs.filter_by(status="failed").update({"status": "queued", "stage": "Queued"}):
        raise HTTPException(status_code=409, detail="Only a failed upload can be retried")
    db.commit()
    request.app.state.indexing.submit(job_id)
    return {"id": job_id}


@router.get("/document-scope")
def document_scope(chat_id: Optional[str] = None, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    if chat_id:
        _get_owned_chat(db, chat_id, user)
    mode, docs = resolve_scope(db, MetadataStore(settings.full_metadata_db_path), chat_id, user.id)
    return {"mode": mode, "documents": [_doc_to_out(doc) for doc in docs]}


@router.get("/chats/{chat_id}/documents", response_model=List[DocumentOut])
def list_chat_documents(chat_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _get_owned_chat(db, chat_id, user)
    doc_ids = [row.doc_id for row in db.query(ChatDocument.doc_id).filter(ChatDocument.chat_id == chat_id)]

    metadata_store = MetadataStore(settings.full_metadata_db_path)
    docs = []
    for doc_id in doc_ids:
        doc = metadata_store.get_document(doc_id)
        if doc:
            docs.append(_doc_to_out(doc))
    return docs


@router.get("/documents", response_model=List[DocumentOut])
def list_my_documents(user: User = Depends(get_current_user)):
    metadata_store = MetadataStore(settings.full_metadata_db_path)
    return [_doc_to_out(d) for d in metadata_store.list_documents(owner_user_id=user.id)]


@router.get("/documents/{doc_id}/file")
def get_document_file(doc_id: str, user: User = Depends(get_current_user)):
    """Serves the original PDF so citation chips can link straight to the
    source page (`#page=N`) in the browser's native PDF viewer. Same
    visibility rule as everywhere else: legacy/CLI-ingested docs (no
    owner) are visible to everyone, a user's own upload is visible to
    them, anything else 404s rather than revealing it exists."""
    metadata_store = MetadataStore(settings.full_metadata_db_path)
    doc = metadata_store.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")

    owner = doc.get("owner_user_id")
    if owner is not None and owner != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")

    path = _resolve_file_path(doc["file_path"])
    if not path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source file missing on disk")

    return FileResponse(
        path,
        media_type="application/pdf",
        filename=doc.get("file_name") or path.name,
        # Inline, not attachment — a forced download wouldn't open in the
        # browser's PDF viewer, which is what makes the #page=N deep link work.
        content_disposition_type="inline",
    )


@router.post("/documents/{doc_id}/share", response_model=DocumentOut)
def set_document_shared(doc_id: str, share: bool, user: User = Depends(get_current_user)):
    metadata_store = MetadataStore(settings.full_metadata_db_path)
    doc = metadata_store.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    if doc.get("owner_user_id") != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You don't own this document")

    metadata_store.set_shared(doc_id, share)
    return _doc_to_out(metadata_store.get_document(doc_id))


@router.delete("/chats/{chat_id}/documents/{doc_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_document_from_chat(
    chat_id: str, doc_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    """Un-scopes a document from this chat. Does not delete the document
    itself (it may be shared or used by other chats)."""
    _get_owned_chat(db, chat_id, user)
    db.query(ChatDocument).filter(ChatDocument.chat_id == chat_id, ChatDocument.doc_id == doc_id).delete()
    db.commit()
