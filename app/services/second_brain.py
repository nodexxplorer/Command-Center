from dataclasses import dataclass
import hashlib
import logging
import math
import re
from typing import Any

import httpx
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.memory import Memory, MemoryChunk
from app.services.approval_service import create_approval_request
from app.services.gemini_client import GeminiError, generate_structured_json

logger = logging.getLogger(__name__)

# Patterns refused from Second Brain storage (passwords, API keys, tokens).
_SECRET_PATTERNS = [
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
    re.compile(r"\bAQ\.[0-9A-Za-z._-]{20,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\b\d{8,12}:[A-Za-z0-9_-]{30,}\b"),  # Telegram bot token
    re.compile(r"(?i)(password|passwd|api[_ -]?key|secret[_ -]?key|access[_ -]?token|refresh[_ -]?token)\s*[:=]\s*\S{6,}"),
]


class SecretDetectedError(ValueError):
    """Raised when a user tries to store a password, API key, or token in Second Brain."""


@dataclass(frozen=True)
class SearchHit:
    memory_id: int
    chunk_id: int
    title: str
    content: str
    source: str
    created_date: str
    score: float
    is_external_content: bool


def contains_secret(text: str) -> bool:
    return any(pattern.search(text) for pattern in _SECRET_PATTERNS)


def content_sha256(text: str) -> str:
    normalized = " ".join(text.strip().lower().split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def chunk_document(text: str, *, max_chars: int = 800, overlap_chars: int = 120) -> list[str]:
    """Split text into overlapping chunks preferring markdown headings and paragraph breaks."""
    cleaned = text.strip()
    if not cleaned:
        return []
    if len(cleaned) <= max_chars:
        return [cleaned]

    # Split on blank lines or markdown headings while keeping headings attached to content.
    raw_sections = re.split(r"\n{2,}|(?=\n#{1,6}\s)", cleaned)
    sections = [s.strip() for s in raw_sections if s.strip()]

    chunks: list[str] = []
    current = ""
    for section in sections:
        candidate = f"{current}\n\n{section}".strip() if current else section
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                chunks.append(current)
                tail = current[-overlap_chars:].strip() if overlap_chars > 0 else ""
                current = f"{tail}\n\n{section}".strip() if tail else section
            else:
                # Single section exceeds max_chars; slice with overlap.
                start = 0
                while start < len(section):
                    end = min(start + max_chars, len(section))
                    chunks.append(section[start:end].strip())
                    if end >= len(section):
                        break
                    start = max(start + 1, end - overlap_chars)
                current = ""

    if current:
        chunks.append(current)
    return chunks


def _cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def _keyword_score(query: str, text: str) -> float:
    query_terms = {w for w in re.findall(r"[a-z0-9]{2,}", query.lower())}
    if not query_terms:
        return 0.0
    text_terms = set(re.findall(r"[a-z0-9]{2,}", text.lower()))
    overlap = query_terms & text_terms
    return len(overlap) / len(query_terms)


async def embed_text(text: str) -> tuple[list[float], str]:
    """Generate a 768-dim Gemini embedding using the x-goog-api-key header."""
    settings = get_settings()
    if not settings.gemini_api_key:
        raise GeminiError("GEMINI_API_KEY is not configured.")

    model = settings.gemini_embedding_model
    dims = settings.gemini_embedding_dimensions
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:embedContent"
    body = {
        "model": f"models/{model}",
        "content": {"parts": [{"text": text}]},
        "outputDimensionality": dims,
    }
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            url,
            headers={"x-goog-api-key": settings.gemini_api_key},
            json=body,
        )
        resp.raise_for_status()
        data = resp.json()

    values = data.get("embedding", {}).get("values", [])
    if not isinstance(values, list) or not values:
        raise GeminiError("Gemini embedding response was empty.")
    return [float(v) for v in values], model


async def save_memory(
    db: Session,
    *,
    title: str,
    content: str,
    source: str = "telegram",
    source_type: str = "text",
    tags: str = "",
    embed_fn=None,
) -> dict[str, Any]:
    """Save a memory with secret rejection, exact-duplicate skipping, and overlapping chunks."""
    if contains_secret(content) or contains_secret(title):
        raise SecretDetectedError(
            "Refused to save: detected what looks like a password, API key, or token."
        )

    digest = content_sha256(content)
    existing = db.scalar(select(Memory).where(Memory.content_hash == digest))
    if existing is not None:
        return {"status": "duplicate_skipped", "memory_id": existing.id, "title": existing.title}

    is_external = source_type in ("link", "pdf")
    memory = Memory(
        title=title.strip()[:300] or "Untitled memory",
        content=content.strip(),
        content_hash=digest,
        source=source,
        source_type=source_type,
        is_external_content=is_external,
        tags=tags,
    )
    db.add(memory)
    db.flush()

    embedder = embed_fn or embed_text
    chunks = chunk_document(content)
    settings = get_settings()
    stored_chunks = 0

    for idx, chunk_text in enumerate(chunks):
        try:
            vector, model_name = await embedder(chunk_text)
        except Exception as exc:
            logger.warning("Embedding failed for chunk %s; storing with empty vector: %s", idx, exc)
            vector, model_name = [], settings.gemini_embedding_model

        db.add(
            MemoryChunk(
                memory_id=memory.id,
                chunk_index=idx,
                content=chunk_text,
                embedding_model=model_name,
                embedding_dimensions=len(vector) if vector else settings.gemini_embedding_dimensions,
                embedding_json=vector,
            )
        )
        stored_chunks += 1

    db.commit()
    db.refresh(memory)
    return {
        "status": "saved",
        "memory_id": memory.id,
        "title": memory.title,
        "chunks": stored_chunks,
        "is_external_content": is_external,
    }


def list_memories(db: Session, *, limit: int = 25) -> list[Memory]:
    return list(
        db.scalars(select(Memory).order_by(Memory.created_at.desc()).limit(limit)).all()
    )


def delete_memory(db: Session, memory_id: int) -> bool:
    """Delete a memory and all of its chunks so it never appears again."""
    memory = db.get(Memory, memory_id)
    if memory is None:
        return False
    db.execute(delete(MemoryChunk).where(MemoryChunk.memory_id == memory_id))
    db.delete(memory)
    db.commit()
    return True


async def search_memories(
    db: Session,
    *,
    query: str,
    top_k: int = 4,
    min_score: float = 0.25,
    embed_fn=None,
) -> list[SearchHit]:
    """Hybrid search combining vector cosine similarity and keyword overlap."""
    rows = db.execute(
        select(MemoryChunk, Memory).join(Memory, MemoryChunk.memory_id == Memory.id)
    ).all()
    if not rows:
        return []

    query_vec: list[float] = []
    embedder = embed_fn or embed_text
    try:
        query_vec, _ = await embedder(query)
    except Exception as exc:
        logger.warning("Query embedding unavailable; falling back to keyword search: %s", exc)

    hits: list[SearchHit] = []
    for chunk, memory in rows:
        kw_score = _keyword_score(query, f"{memory.title} {chunk.content}")
        vec_score = _cosine_similarity(query_vec, chunk.embedding_json or []) if query_vec else 0.0
        combined = (0.65 * vec_score + 0.35 * kw_score) if query_vec else kw_score
        if combined >= min_score:
            hits.append(
                SearchHit(
                    memory_id=memory.id,
                    chunk_id=chunk.id,
                    title=memory.title,
                    content=chunk.content,
                    source=memory.source,
                    created_date=memory.created_at.strftime("%Y-%m-%d"),
                    score=round(combined, 4),
                    is_external_content=memory.is_external_content,
                )
            )

    hits.sort(key=lambda h: h.score, reverse=True)
    return hits[:top_k]


async def answer_memory_question(
    db: Session,
    *,
    question: str,
    embed_fn=None,
) -> str:
    """Answer a question using ONLY retrieved Second Brain chunks, citing source & date."""
    hits = await search_memories(db, query=question, embed_fn=embed_fn)
    if not hits:
        return "I don't have that."

    context = "\n\n".join(
        f"[Source: {h.source} | Date: {h.created_date} | Title: {h.title}]\n{h.content}"
        for h in hits
    )
    prompt = (
        "Answer the user's question using ONLY the saved notes below. "
        "Cite the source and date for each claim. "
        "If the notes do not clearly answer the question, respond with exact text: I don't have that. "
        "Return JSON with key: answer (string).\n\n"
        f"Question: {question}\n\nNotes:\n{context}"
    )
    try:
        raw = await generate_structured_json(db, module="second_brain", prompt=prompt)
        answer = str(raw.get("answer", "")).strip()
        if answer:
            return answer
    except Exception as exc:
        logger.warning("Gemini answer synthesis failed, returning cited snippets: %s", exc)

    lines = ["Here is what I found:"]
    for h in hits:
        lines.append(f"• ({h.source}, {h.created_date}) {h.title}: {h.content[:220]}")
    return "\n".join(lines)


def suggest_near_duplicate_merges(
    db: Session,
    *,
    similarity_threshold: float = 0.85,
) -> list[int]:
    """Find near-duplicate memories and create pending approval requests (never auto-merge)."""
    memories = list(db.scalars(select(Memory).order_by(Memory.id.asc())).all())
    approval_ids: list[int] = []

    def _tokens(text: str) -> set[str]:
        return set(re.findall(r"[a-z0-9]{2,}", text.lower()))

    for i in range(len(memories)):
        tokens_a = _tokens(memories[i].content)
        if not tokens_a:
            continue
        for j in range(i + 1, len(memories)):
            tokens_b = _tokens(memories[j].content)
            if not tokens_b:
                continue
            jaccard = len(tokens_a & tokens_b) / len(tokens_a | tokens_b)
            if jaccard >= similarity_threshold:
                req = create_approval_request(
                    db,
                    action="memory.merge",
                    summary=f"Merge near-duplicate memories #{memories[i].id} and #{memories[j].id} ({jaccard:.0%} similar)",
                    exact_inputs={
                        "keep_memory_id": memories[i].id,
                        "merge_memory_id": memories[j].id,
                        "similarity": round(jaccard, 3),
                    },
                )
                approval_ids.append(req.id)
    return approval_ids
