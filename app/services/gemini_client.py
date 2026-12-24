import base64
from datetime import datetime
import json
import logging
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.model_usage import ModelUsage

logger = logging.getLogger(__name__)


class GeminiError(RuntimeError):
    pass


class CaptureExtraction(BaseModel):
    kind: str = Field(default="task", description="One of: task, reminder, note")
    title: str
    priority: str = Field(default="medium", description="One of: low, medium, high")
    due_iso: str | None = Field(default=None, description="ISO-8601 datetime if clearly stated, else null")
    project: str | None = None
    clarifying_question: str | None = Field(
        default=None,
        description="If the date or project is ambiguous, ask one short question instead of guessing.",
    )


class TopThreeItem(BaseModel):
    title: str
    reason: str


class BriefingRanking(BaseModel):
    top_three: list[TopThreeItem] = Field(default_factory=list, max_length=3)
    summary_line: str = ""


def _record_usage(
    db: Session,
    *,
    module: str,
    model: str,
    usage_metadata: dict[str, Any],
) -> None:
    input_tokens = int(usage_metadata.get("promptTokenCount", 0) or 0)
    output_tokens = int(usage_metadata.get("candidatesTokenCount", 0) or 0)
    # Approximate placeholder pricing for flash model; refine in Phase 7 dashboard.
    est_cost = (input_tokens * 0.0000001) + (output_tokens * 0.0000004)
    db.add(
        ModelUsage(
            module=module,
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            estimated_cost_usd=round(est_cost, 6),
        )
    )
    db.commit()


async def generate_structured_json(
    db: Session,
    *,
    module: str,
    prompt: str,
    model: str | None = None,
) -> dict[str, Any]:
    """Call Gemini REST API with JSON output mode and record usage."""
    settings = get_settings()
    if not settings.gemini_api_key:
        raise GeminiError("GEMINI_API_KEY is not configured.")

    target_model = model or settings.gemini_fast_model
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{target_model}:generateContent"

    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.2,
        },
    }

    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            url,
            headers={"x-goog-api-key": settings.gemini_api_key},
            json=body,
        )
        resp.raise_for_status()
        data = resp.json()

    _record_usage(
        db,
        module=module,
        model=target_model,
        usage_metadata=data.get("usageMetadata", {}),
    )

    try:
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        return json.loads(text)
    except (KeyError, IndexError, json.JSONDecodeError) as exc:
        raise GeminiError("Gemini returned invalid structured JSON.") from exc


def _current_time_context() -> str:
    tz_name = get_settings().timezone
    now_local = datetime.now(ZoneInfo(tz_name))
    return f"{now_local.strftime('%A, %Y-%m-%d %H:%M')} ({tz_name}, UTC{now_local.strftime('%z')})"


async def extract_quick_capture(db: Session, user_text: str) -> CaptureExtraction:
    now_ctx = _current_time_context()
    prompt = (
        "Extract a structured personal-assistant capture item from the user's message. "
        f"Current date and time: {now_ctx}. "
        "Resolve relative dates like 'today', 'tomorrow', or 'next Friday' relative to the current date and time above. "
        "Always include the timezone offset in due_iso (ISO-8601). "
        "If no date/time is given or it is ambiguous, set due_iso to null and ask one short clarifying_question instead of guessing. "
        "Return JSON with keys: kind ('task'|'reminder'|'note'), title (short string), "
        "priority ('low'|'medium'|'high'), due_iso (ISO-8601 string or null), "
        "project (string or null), clarifying_question (string or null).\n\n"
        f"Message: {user_text}"
    )
    raw = await generate_structured_json(db, module="quick_capture", prompt=prompt)
    return CaptureExtraction.model_validate(raw)


async def rank_morning_briefing(db: Session, facts: dict[str, Any]) -> BriefingRanking:
    prompt = (
        "You are ranking a morning briefing for a private Telegram assistant. "
        "Code already collected the facts below. Pick up to 3 items that matter most today "
        "and give ONE short reason each. Keep it phone-readable in under a minute. "
        "Return JSON with keys: summary_line (string), top_three (list of {title, reason}).\n\n"
        f"Facts:\n{json.dumps(facts, indent=2)}"
    )
    raw = await generate_structured_json(db, module="morning_briefing", prompt=prompt)
    return BriefingRanking.model_validate(raw)


async def transcribe_and_extract_voice_note(
    db: Session,
    *,
    audio_bytes: bytes,
    mime_type: str = "audio/ogg",
) -> CaptureExtraction:
    """Send Telegram voice audio to Gemini and extract a structured task/reminder/note."""
    settings = get_settings()
    if not settings.gemini_api_key:
        raise GeminiError("GEMINI_API_KEY is not configured.")

    target_model = settings.gemini_fast_model
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{target_model}:generateContent"
    encoded = base64.b64encode(audio_bytes).decode("ascii")
    now_ctx = _current_time_context()
    prompt = (
        "Listen to this voice note and extract a structured item. "
        f"Current date and time: {now_ctx}. "
        "Resolve relative dates like 'today', 'tomorrow', or 'next Friday' relative to the current date and time above. "
        "Always include the timezone offset in due_iso (ISO-8601). "
        "If date/time is unclear, set due_iso to null and ask one short clarifying_question instead of guessing. "
        "Return JSON with keys: kind ('task'|'reminder'|'note'), title (short string), "
        "priority ('low'|'medium'|'high'), due_iso (ISO-8601 string or null), "
        "project (string or null), clarifying_question (string or null)."
    )
    body = {
        "contents": [
            {
                "parts": [
                    {"text": prompt},
                    {"inlineData": {"mimeType": mime_type, "data": encoded}},
                ]
            }
        ],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2},
    }

    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            url,
            headers={"x-goog-api-key": settings.gemini_api_key},
            json=body,
        )
        resp.raise_for_status()
        data = resp.json()

    _record_usage(
        db,
        module="voice_note",
        model=target_model,
        usage_metadata=data.get("usageMetadata", {}),
    )
    try:
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        return CaptureExtraction.model_validate(json.loads(text))
    except (KeyError, IndexError, json.JSONDecodeError) as exc:
        raise GeminiError("Gemini returned invalid structured JSON for voice note.") from exc
