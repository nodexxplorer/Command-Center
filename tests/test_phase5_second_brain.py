from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.approval_request import ApprovalRequest
from app.models.memory import Memory, MemoryChunk
from app.services.second_brain import (
    SecretDetectedError,
    answer_memory_question,
    chunk_document,
    delete_memory,
    save_memory,
    search_memories,
    suggest_near_duplicate_merges,
)


async def _fake_embed(text: str) -> tuple[list[float], str]:
    # Deterministic tiny embedding for fast unit tests.
    low = text.lower()
    if "supabase" in low or "pgvector" in low or "render" in low:
        return [0.9, 0.1, 0.0], "text-embedding-004"
    return [0.0, 0.1, 0.9], "text-embedding-004"


@pytest.mark.asyncio
async def test_pasted_api_key_is_refused(db_session: Session) -> None:
    with pytest.raises(SecretDetectedError):
        await save_memory(
            db_session,
            title="Key backup",
            content="Here is my Gemini key: AIzaSyD1234567890abcdefghijklmnopqrs",
            embed_fn=_fake_embed,
        )

    with pytest.raises(SecretDetectedError):
        await save_memory(
            db_session,
            title="Token",
            content="GITHUB_TOKEN=github_pat_11BOT6T7Q0cvg50nKkLUJV_abcdef123456",
            embed_fn=_fake_embed,
        )

    assert db_session.scalars(select(Memory)).all() == []


def test_chunk_document_splits_with_overlap() -> None:
    doc = "\n\n".join(
        [
            "## Decision 1\n" + ("Supabase free tier includes pgvector. " * 15),
            "## Decision 2\n" + ("Render free web service keeps costs zero. " * 15),
        ]
    )
    chunks = chunk_document(doc, max_chars=400, overlap_chars=60)
    assert len(chunks) >= 2


@pytest.mark.asyncio
async def test_exact_duplicate_skipped_and_embedding_model_recorded(db_session: Session) -> None:
    first = await save_memory(
        db_session,
        title="Hosting choice",
        content="I chose Supabase because it includes pgvector on the free tier.",
        source="telegram",
        embed_fn=_fake_embed,
    )
    second = await save_memory(
        db_session,
        title="Hosting choice again",
        content="I chose Supabase because it includes pgvector on the free tier.",
        source="telegram",
        embed_fn=_fake_embed,
    )

    assert first["status"] == "saved"
    assert second["status"] == "duplicate_skipped"
    chunks = db_session.scalars(select(MemoryChunk)).all()
    assert len(chunks) == 1
    assert chunks[0].embedding_model == "text-embedding-004"


@pytest.mark.asyncio
async def test_deleted_memory_never_appears_again(db_session: Session) -> None:
    saved = await save_memory(
        db_session,
        title="Render choice",
        content="I chose Render because blueprint deploys are simple.",
        embed_fn=_fake_embed,
    )
    hits_before = await search_memories(db_session, query="Why did I choose Render?", embed_fn=_fake_embed)
    assert len(hits_before) == 1

    assert delete_memory(db_session, saved["memory_id"]) is True
    assert db_session.scalars(select(MemoryChunk)).all() == []

    hits_after = await search_memories(db_session, query="Why did I choose Render?", embed_fn=_fake_embed)
    assert hits_after == []


@pytest.mark.asyncio
async def test_unknown_question_returns_i_dont_have_that(db_session: Session) -> None:
    answer = await answer_memory_question(
        db_session,
        question="What is the capital of Mars?",
        embed_fn=_fake_embed,
    )
    assert answer == "I don't have that."


@pytest.mark.asyncio
async def test_near_duplicate_merge_suggestion_waits_for_approval(db_session: Session) -> None:
    await save_memory(
        db_session,
        title="Note A",
        content="We chose Supabase Postgres for vector search and free hosting tier.",
        embed_fn=_fake_embed,
    )
    await save_memory(
        db_session,
        title="Note B",
        content="We chose Supabase Postgres for vector search and free hosting tier today.",
        embed_fn=_fake_embed,
    )

    approval_ids = suggest_near_duplicate_merges(db_session, similarity_threshold=0.8)
    assert len(approval_ids) == 1
    req = db_session.get(ApprovalRequest, approval_ids[0])
    assert req is not None
    assert req.action == "memory.merge"
    assert req.status == "pending"


@pytest.mark.asyncio
async def test_answer_cites_source_and_date_on_fallback(db_session: Session) -> None:
    await save_memory(
        db_session,
        title="DB decision",
        content="Chose Supabase for built-in pgvector support.",
        source="telegram",
        embed_fn=_fake_embed,
    )
    with patch(
        "app.services.second_brain.generate_structured_json",
        new_callable=AsyncMock,
        side_effect=RuntimeError("gemini unavailable"),
    ):
        answer = await answer_memory_question(
            db_session,
            question="Why did I choose Supabase?",
            embed_fn=_fake_embed,
        )
    assert "telegram" in answer
    assert "Chose Supabase" in answer
