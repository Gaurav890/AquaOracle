"""Resolve the source preview and the retrieval filter from the same documents."""

from typing import List, Optional

from sqlalchemy.orm import Session

from src.chat.models import ChatDocument
from src.indexing.metadata_store import MetadataStore


def resolve_scope(db: Session, metadata_store: MetadataStore, chat_id: Optional[str], user_id: str):
    attached = set()
    if chat_id:
        attached = {row.doc_id for row in db.query(ChatDocument.doc_id).filter_by(chat_id=chat_id)}
    visible = metadata_store.list_documents(owner_user_id=user_id)
    if attached:
        return "attached", [doc for doc in visible if doc["doc_id"] in attached]
    return "library", [doc for doc in visible if doc["is_shared"] or doc["owner_user_id"] is None]


def get_allowed_doc_ids(db: Session, metadata_store: MetadataStore, chat_id: str, user_id: str) -> List[str]:
    _, documents = resolve_scope(db, metadata_store, chat_id, user_id)
    return [doc["doc_id"] for doc in documents]
