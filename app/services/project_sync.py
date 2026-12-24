from datetime import UTC, datetime
import hashlib
import hmac
import logging
import re
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.project import Project
from app.models.project_repository import ProjectRepository
from app.models.task import Task
from app.models.webhook_delivery import GitHubWebhookDelivery
from app.services.action_logger import log_action

logger = logging.getLogger(__name__)


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or "project"


def verify_github_signature(raw_body: bytes, signature_header: str | None, secret: str) -> bool:
    """Verify GitHub webhook X-Hub-Signature-256 using constant-time HMAC-SHA256."""
    if not secret or not signature_header:
        return False
    if not signature_header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(
        secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(signature_header, expected)


def get_or_create_project_for_repo(
    db: Session,
    *,
    full_name: str,
    github_repo_id: int | None = None,
    default_branch: str = "main",
) -> tuple[Project, ProjectRepository]:
    """Find or create the Project + ProjectRepository link.

    Matches by immutable github_repo_id first so a renamed repository stays linked
    to the exact same project and tasks.
    """
    repo_link: ProjectRepository | None = None
    if github_repo_id is not None:
        repo_link = db.scalar(
            select(ProjectRepository).where(ProjectRepository.github_repo_id == github_repo_id)
        )
    if repo_link is None:
        repo_link = db.scalar(
            select(ProjectRepository).where(ProjectRepository.full_name == full_name)
        )

    if repo_link is not None:
        # Update full_name if the repository was renamed on GitHub.
        changed = False
        if repo_link.full_name != full_name:
            repo_link.full_name = full_name
            changed = True
        if github_repo_id is not None and repo_link.github_repo_id != github_repo_id:
            repo_link.github_repo_id = github_repo_id
            changed = True
        if default_branch and repo_link.default_branch != default_branch:
            repo_link.default_branch = default_branch
            changed = True
        if changed:
            db.commit()
            db.refresh(repo_link)
        project = db.get(Project, repo_link.project_id)
        assert project is not None
        return project, repo_link

    repo_short_name = full_name.split("/")[-1]
    slug = _slugify(repo_short_name)
    project = db.scalar(select(Project).where(Project.slug == slug))
    if project is None:
        project = Project(
            name=repo_short_name,
            slug=slug,
            status="active",
            priority="medium",
            description=f"Tracked GitHub repository {full_name}",
        )
        db.add(project)
        db.flush()

    repo_link = ProjectRepository(
        project_id=project.id,
        github_repo_id=github_repo_id,
        full_name=full_name,
        default_branch=default_branch,
    )
    db.add(repo_link)
    db.commit()
    db.refresh(project)
    db.refresh(repo_link)
    return project, repo_link


def recalculate_project_progress(db: Session, project_id: int) -> Project | None:
    """Recalculate progress_pct from completed/total tasks linked to a project."""
    project = db.get(Project, project_id)
    if project is None:
        return None
    tasks = list(db.scalars(select(Task).where(Task.project_id == project_id)).all())
    if not tasks:
        project.progress_pct = 0.0
    else:
        done_count = sum(1 for t in tasks if t.status == "done")
        project.progress_pct = round((done_count / len(tasks)) * 100.0, 1)
    project.last_activity_at = datetime.now(UTC)
    db.commit()
    db.refresh(project)
    return project


def upsert_github_task(
    db: Session,
    *,
    project_id: int,
    source: str,  # "github_issue" | "github_pr"
    external_id: str,
    title: str,
    is_closed: bool,
    notes: str = "",
) -> Task:
    """Create or update a task synced from GitHub (idempotent on source + external_id)."""
    existing = db.scalar(
        select(Task).where(Task.source == source, Task.external_id == external_id)
    )
    now = datetime.now(UTC)
    if existing is None:
        task = Task(
            project_id=project_id,
            title=title.strip()[:300],
            kind="task",
            status="done" if is_closed else "open",
            priority="medium",
            completed_at=now if is_closed else None,
            source=source,
            external_id=external_id,
            notes=notes,
        )
        db.add(task)
        db.commit()
        db.refresh(task)
    else:
        existing.project_id = project_id
        existing.title = title.strip()[:300]
        if is_closed:
            existing.status = "done"
            existing.completed_at = existing.completed_at or now
        else:
            existing.status = "open"
            existing.completed_at = None
        if notes:
            existing.notes = notes
        db.commit()
        db.refresh(existing)
        task = existing

    recalculate_project_progress(db, project_id)
    return task


def process_github_webhook_event(
    db: Session,
    *,
    delivery_id: str,
    event_type: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Process a verified GitHub webhook event idempotently by X-GitHub-Delivery."""
    # Record delivery ID first to guarantee duplicate deliveries change nothing.
    delivery = GitHubWebhookDelivery(
        delivery_id=delivery_id,
        event_type=event_type,
        status="processing",
    )
    db.add(delivery)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return {"status": "duplicate_skipped", "delivery_id": delivery_id}

    db.refresh(delivery)

    repo_data = payload.get("repository") or {}
    full_name = str(repo_data.get("full_name", "")).strip()
    github_repo_id = repo_data.get("id")
    default_branch = str(repo_data.get("default_branch", "main"))

    if not full_name:
        delivery.status = "ignored"
        db.commit()
        return {"status": "ignored", "reason": "missing_repository"}

    project, repo_link = get_or_create_project_for_repo(
        db,
        full_name=full_name,
        github_repo_id=int(github_repo_id) if github_repo_id is not None else None,
        default_branch=default_branch,
    )

    result_status = "ignored"

    if event_type == "repository" and payload.get("action") == "renamed":
        # Repo link already updated via github_repo_id above.
        repo_link.last_synced_at = datetime.now(UTC)
        db.commit()
        result_status = "repo_renamed"

    elif event_type == "issues" and isinstance(payload.get("issue"), dict):
        issue = payload["issue"]
        action = str(payload.get("action", ""))
        issue_id = str(issue.get("id") or f"{repo_link.github_repo_id or full_name}#{issue['number']}")
        is_closed = str(issue.get("state", "open")).lower() == "closed"
        upsert_github_task(
            db,
            project_id=project.id,
            source="github_issue",
            external_id=issue_id,
            title=str(issue.get("title", "")),
            is_closed=is_closed,
            notes=str(issue.get("html_url", "")),
        )
        result_status = f"issue_{action or ('closed' if is_closed else 'open')}"

    elif event_type == "pull_request" and isinstance(payload.get("pull_request"), dict):
        pr = payload["pull_request"]
        action = str(payload.get("action", ""))
        pr_id = str(pr.get("id") or f"{repo_link.github_repo_id or full_name}#pr{pr['number']}")
        is_closed = str(pr.get("state", "open")).lower() == "closed" or bool(pr.get("merged"))
        merged_tag = " [merged]" if pr.get("merged") else ""
        upsert_github_task(
            db,
            project_id=project.id,
            source="github_pr",
            external_id=pr_id,
            title=f"{pr.get('title', '')}{merged_tag}",
            is_closed=is_closed,
            notes=str(pr.get("html_url", "")),
        )
        result_status = f"pr_{action or ('closed' if is_closed else 'open')}"

    delivery.status = result_status
    db.commit()

    log_action(
        db,
        action=f"github.webhook.{event_type}",
        actor="github_webhook",
        source="github",
        decision="allow",
        status="executed",
        reason=f"Processed delivery {delivery_id} ({result_status}).",
        # GitHub issue/PR text is untrusted external content; mark it explicitly.
        triggered_by_untrusted_content=True,
        payload={"delivery_id": delivery_id, "repo": full_name, "result": result_status},
    )
    return {
        "status": result_status,
        "delivery_id": delivery_id,
        "project_id": project.id,
        "repo": repo_link.full_name,
    }


async def sync_configured_repositories(db: Session) -> dict[str, Any]:
    """Nightly / initial full read-only sync of issues and PRs for configured repos."""
    settings = get_settings()
    if not settings.github_token:
        return {"status": "skipped", "reason": "GITHUB_TOKEN not configured"}
    repos = settings.github_repos_list
    if not repos:
        return {"status": "skipped", "reason": "GITHUB_REPOS empty"}

    headers = {
        "Authorization": f"Bearer {settings.github_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    synced_repos: list[str] = []
    errors: list[str] = []
    now = datetime.now(UTC)

    async with httpx.AsyncClient(timeout=20.0, headers=headers) as client:
        for repo in repos:
            try:
                repo_resp = await client.get(f"https://api.github.com/repos/{repo}")
                repo_resp.raise_for_status()
                repo_json = repo_resp.json()
                project, repo_link = get_or_create_project_for_repo(
                    db,
                    full_name=str(repo_json["full_name"]),
                    github_repo_id=int(repo_json["id"]),
                    default_branch=str(repo_json.get("default_branch", "main")),
                )

                issues_resp = await client.get(
                    f"https://api.github.com/repos/{repo_link.full_name}/issues",
                    params={"state": "all", "per_page": 50},
                )
                issues_resp.raise_for_status()
                for item in issues_resp.json():
                    if "pull_request" in item:
                        continue
                    upsert_github_task(
                        db,
                        project_id=project.id,
                        source="github_issue",
                        external_id=str(item["id"]),
                        title=str(item.get("title", "")),
                        is_closed=str(item.get("state", "open")).lower() == "closed",
                        notes=str(item.get("html_url", "")),
                    )

                prs_resp = await client.get(
                    f"https://api.github.com/repos/{repo_link.full_name}/pulls",
                    params={"state": "all", "per_page": 50},
                )
                prs_resp.raise_for_status()
                for pr in prs_resp.json():
                    is_merged = bool(pr.get("merged_at"))
                    tag = " [merged]" if is_merged else ""
                    upsert_github_task(
                        db,
                        project_id=project.id,
                        source="github_pr",
                        external_id=str(pr["id"]),
                        title=f"{pr.get('title', '')}{tag}",
                        is_closed=str(pr.get("state", "open")).lower() == "closed" or is_merged,
                        notes=str(pr.get("html_url", "")),
                    )

                repo_link.last_synced_at = now
                db.commit()
                synced_repos.append(repo_link.full_name)
            except Exception as exc:
                logger.warning("Failed to sync repo %s: %s", repo, exc)
                errors.append(f"{repo}: {exc}")

    return {"status": "ok", "synced": synced_repos, "errors": errors}
