"""Persistent upload queue for the single-process embedded index."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from loguru import logger
from sqlalchemy import text

from src.chat.models import Chat, ChatDocument, IndexingJob
from src.core.db import new_session
from src.document_processing.ingestion_service import ingest_pdf


def _run(job_id: str):
    def progress(stage):
        with new_session() as db:
            db.query(IndexingJob).filter_by(id=job_id).update({"stage": stage})
            db.commit()

    try:
        with new_session() as db:
            job = db.get(IndexingJob, job_id)
            if job is None or job.status != "queued":
                return
            job.status = "running"
            job.stage = "Preparing PDF"
            path = Path(job.path)
            owner = db.get(Chat, job.chat_id).user_id
            db.commit()

        # Keep the upload private until indexing, sharing, and attachment succeed.
        result = ingest_pdf(path, on_progress=progress, owner_user_id=owner, is_shared=False)
        if not result.success:
            raise ValueError(result.error or "Could not index this PDF")

        with new_session() as db:
            job = db.get(IndexingJob, job_id)
            if job is None:
                return
            db.add(ChatDocument(chat_id=job.chat_id, doc_id=result.doc_id))
            if job.share:
                db.execute(text("UPDATE documents SET is_shared = 1 WHERE doc_id = :id AND owner_user_id = :owner"),
                           {"id": result.doc_id, "owner": owner})
            job.doc_id = result.doc_id
            job.status = "ready"
            job.stage = "Ready"
            db.commit()
    except Exception as exc:
        logger.exception("PDF indexing job failed")
        with new_session() as db:
            db.query(IndexingJob).filter_by(id=job_id).update({"status": "failed", "stage": str(exc)})
            db.commit()


class IndexingQueue:
    def __init__(self):
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pdf-index")
        with new_session() as db:
            db.query(IndexingJob).filter_by(status="running").update({"status": "queued", "stage": "Queued"})
            db.commit()
            waiting = db.query(IndexingJob.id).filter_by(status="queued").order_by(IndexingJob.created_at).all()
        for job in waiting:
            self.submit(job.id)

    def submit(self, job_id):
        self.executor.submit(_run, job_id)

    def close(self):
        self.executor.shutdown(wait=True, cancel_futures=True)
