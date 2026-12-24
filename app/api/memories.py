from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.system import require_internal_token
from app.db.session import get_db
from app.services.second_brain import (
    SecretDetectedError,
    answer_memory_question,
    delete_memory,
    list_memories,
    save_memory,
)

router = APIRouter(
    prefix="/api/v1/memories",
    tags=["memories"],
    dependencies=[Depends(require_internal_token)],
)


class MemoryCreatePayload(BaseModel):
    title: str
    content: str
    source: str = "api"
    source_type: str = "text"
    tags: str = ""


class MemoryQueryPayload(BaseModel):
    question: str


@router.get("")
def get_memories(db: Session = Depends(get_db)) -> list[dict]:
    items = list_memories(db)
    return [
        {
            "id": m.id,
            "title": m.title,
            "source": m.source,
            "source_type": m.source_type,
            "created_at": m.created_at.isoformat(),
        }
        for m in items
    ]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_memory(payload: MemoryCreatePayload, db: Session = Depends(get_db)) -> dict:
    try:
        return await save_memory(
            db,
            title=payload.title,
            content=payload.content,
            source=payload.source,
            source_type=payload.source_type,
            tags=payload.tags,
        )
    except SecretDetectedError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/ask")
async def ask_memories(payload: MemoryQueryPayload, db: Session = Depends(get_db)) -> dict:
    answer = await answer_memory_question(db, question=payload.question)
    return {"answer": answer}


@router.delete("/{memory_id}")
def remove_memory(memory_id: int, db: Session = Depends(get_db)) -> dict:
    if not delete_memory(db, memory_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Memory not found.")
    return {"status": "deleted", "memory_id": memory_id}
