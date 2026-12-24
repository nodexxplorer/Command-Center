import logging
from typing import Any

import httpx

from app.config import get_settings

logger = logging.getLogger(__name__)


async def send_telegram_message(
    chat_id: int,
    text: str,
    *,
    reply_markup: dict[str, Any] | None = None,
) -> bool:
    """Send a plain-text message via the Telegram Bot API, optionally with inline buttons."""
    settings = get_settings()
    if not settings.telegram_bot_token:
        logger.warning("TELEGRAM_BOT_TOKEN not configured; skipping reply to chat_id=%s", chat_id)
        return False

    payload: dict[str, Any] = {"chat_id": chat_id, "text": text}
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup

    url = f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(url, json=payload)
            response.raise_for_status()
            return True
    except httpx.HTTPError as exc:
        logger.error("Failed to send Telegram message: %s", exc)
        return False


async def answer_callback_query(callback_query_id: str, text: str = "") -> bool:
    """Acknowledge a Telegram inline keyboard button press."""
    settings = get_settings()
    if not settings.telegram_bot_token:
        return False

    url = f"https://api.telegram.org/bot{settings.telegram_bot_token}/answerCallbackQuery"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(
                url,
                json={"callback_query_id": callback_query_id, "text": text},
            )
            response.raise_for_status()
            return True
    except httpx.HTTPError as exc:
        logger.error("Failed to answer Telegram callback query: %s", exc)
        return False


async def download_telegram_file(file_id: str) -> bytes | None:
    """Download a Telegram voice/audio file by file_id."""
    settings = get_settings()
    if not settings.telegram_bot_token:
        return None

    meta_url = f"https://api.telegram.org/bot{settings.telegram_bot_token}/getFile"
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            meta_resp = await client.get(meta_url, params={"file_id": file_id})
            meta_resp.raise_for_status()
            file_path = meta_resp.json().get("result", {}).get("file_path")
            if not file_path:
                return None
            file_url = f"https://api.telegram.org/file/bot{settings.telegram_bot_token}/{file_path}"
            file_resp = await client.get(file_url)
            file_resp.raise_for_status()
            return file_resp.content
    except httpx.HTTPError as exc:
        logger.error("Failed to download Telegram file: %s", exc)
        return None
