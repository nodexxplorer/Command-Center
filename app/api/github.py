import json
import logging

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.session import get_db
from app.services.project_sync import process_github_webhook_event, verify_github_signature

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/webhooks", tags=["github"])


@router.post("/github", status_code=status.HTTP_202_ACCEPTED)
async def github_webhook(
    request: Request,
    db: Session = Depends(get_db),
    x_hub_signature_256: str | None = Header(default=None),
    x_github_event: str = Header(default="unknown"),
    x_github_delivery: str | None = Header(default=None),
) -> dict[str, str]:
    """Receive GitHub webhooks with HMAC-SHA256 verification and delivery-ID deduplication."""
    settings = get_settings()
    raw_body = await request.body()

    if not verify_github_signature(raw_body, x_hub_signature_256, settings.github_webhook_secret):
        logger.warning("Rejected GitHub webhook with invalid or missing X-Hub-Signature-256.")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid GitHub webhook signature.",
        )

    if not x_github_delivery:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing X-GitHub-Delivery header.",
        )

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid JSON payload.",
        ) from exc

    result = process_github_webhook_event(
        db,
        delivery_id=x_github_delivery,
        event_type=x_github_event,
        payload=payload,
    )
    return {
        "status": str(result.get("status", "accepted")),
        "delivery_id": x_github_delivery,
    }
