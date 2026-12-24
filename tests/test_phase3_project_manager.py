from datetime import UTC, datetime, timedelta
import hashlib
import hmac
import json

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.project import Project
from app.models.project_repository import ProjectRepository
from app.models.task import Task
from app.services.project_insights import (
    build_weekly_report,
    draft_changelog,
    find_quiet_projects,
    find_stale_prs,
)
from app.services.project_sync import upsert_github_task


def _sign(body: bytes, secret: str = "test-github-webhook-secret") -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def _issue_payload(
    *,
    repo_id: int = 1001,
    full_name: str = "nodexxplorer/clipX",
    issue_id: int = 5001,
    number: int = 42,
    title: str = "Fix video export",
    state: str = "open",
    action: str = "opened",
) -> dict:
    return {
        "action": action,
        "repository": {
            "id": repo_id,
            "full_name": full_name,
            "default_branch": "main",
        },
        "issue": {
            "id": issue_id,
            "number": number,
            "title": title,
            "state": state,
            "html_url": f"https://github.com/{full_name}/issues/{number}",
        },
    }


def test_github_webhook_rejects_bad_signature(client: TestClient) -> None:
    body = json.dumps(_issue_payload()).encode("utf-8")
    res = client.post(
        "/webhooks/github",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": "sha256=deadbeef",
            "X-GitHub-Event": "issues",
            "X-GitHub-Delivery": "deliv-bad-sig",
        },
    )
    assert res.status_code == 403


def test_github_webhook_duplicate_delivery_is_ignored(client: TestClient, db_session: Session) -> None:
    body = json.dumps(_issue_payload()).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "X-Hub-Signature-256": _sign(body),
        "X-GitHub-Event": "issues",
        "X-GitHub-Delivery": "deliv-dup-1",
    }
    first = client.post("/webhooks/github", content=body, headers=headers)
    second = client.post("/webhooks/github", content=body, headers=headers)

    assert first.status_code == 202
    assert first.json()["status"] == "issue_opened"
    assert second.status_code == 202
    assert second.json()["status"] == "duplicate_skipped"

    tasks = db_session.scalars(select(Task)).all()
    assert len(tasks) == 1


def test_reopened_issue_reopens_task_and_updates_progress(client: TestClient, db_session: Session) -> None:
    # Open -> Closed -> Reopened
    for idx, (action, state) in enumerate(
        [("opened", "open"), ("closed", "closed"), ("reopened", "open")],
        start=1,
    ):
        body = json.dumps(_issue_payload(action=action, state=state)).encode("utf-8")
        res = client.post(
            "/webhooks/github",
            content=body,
            headers={
                "Content-Type": "application/json",
                "X-Hub-Signature-256": _sign(body),
                "X-GitHub-Event": "issues",
                "X-GitHub-Delivery": f"deliv-cycle-{idx}",
            },
        )
        assert res.status_code == 202

        task = db_session.scalar(select(Task).where(Task.external_id == "5001"))
        assert task is not None
        project = db_session.get(Project, task.project_id)
        assert project is not None
        db_session.refresh(task)
        db_session.refresh(project)

        if state == "closed":
            assert task.status == "done"
            assert project.progress_pct == 100.0
        else:
            assert task.status == "open"
            assert project.progress_pct == 0.0


def test_renamed_repository_stays_linked_to_same_project(client: TestClient, db_session: Session) -> None:
    open_body = json.dumps(_issue_payload(repo_id=777, full_name="nodexxplorer/old-name")).encode("utf-8")
    r1 = client.post(
        "/webhooks/github",
        content=open_body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign(open_body),
            "X-GitHub-Event": "issues",
            "X-GitHub-Delivery": "deliv-rename-1",
        },
    )
    assert r1.status_code == 202

    rename_payload = {
        "action": "renamed",
        "repository": {"id": 777, "full_name": "nodexxplorer/new-name", "default_branch": "main"},
    }
    rename_body = json.dumps(rename_payload).encode("utf-8")
    r2 = client.post(
        "/webhooks/github",
        content=rename_body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign(rename_body),
            "X-GitHub-Event": "repository",
            "X-GitHub-Delivery": "deliv-rename-2",
        },
    )
    assert r2.status_code == 202
    assert r2.json()["status"] == "repo_renamed"

    projects = db_session.scalars(select(Project)).all()
    repos = db_session.scalars(select(ProjectRepository)).all()
    assert len(projects) == 1
    assert len(repos) == 1
    assert repos[0].github_repo_id == 777
    assert repos[0].full_name == "nodexxplorer/new-name"


def test_stale_prs_quiet_projects_weekly_report_and_changelog(db_session: Session) -> None:
    old_time = datetime.now(UTC) - timedelta(days=20)
    proj = Project(name="clipX", slug="clipx", status="active", last_activity_at=old_time)
    db_session.add(proj)
    db_session.commit()
    db_session.refresh(proj)

    stale_pr = upsert_github_task(
        db_session,
        project_id=proj.id,
        source="github_pr",
        external_id="pr-1",
        title="Refactor encoder",
        is_closed=False,
    )
    stale_pr.updated_at = old_time
    # Set project activity back to 20 days ago to test quiet detection
    proj.last_activity_at = old_time
    db_session.commit()

    upsert_github_task(
        db_session,
        project_id=proj.id,
        source="github_pr",
        external_id="pr-2",
        title="Add dark mode [merged]",
        is_closed=True,
    )

    assert len(find_stale_prs(db_session)) == 1
    assert len(find_quiet_projects(db_session)) == 0  # merged PR just bumped last_activity_at

    # Force quiet timestamp back
    proj.last_activity_at = old_time
    db_session.commit()
    assert len(find_quiet_projects(db_session)) == 1

    changelog = draft_changelog(db_session)
    assert "Add dark mode" in changelog
    assert "[merged]" not in changelog

    report = build_weekly_report(db_session)
    assert "Done (" in report
    assert "Stuck (" in report
    assert "Refactor encoder" in report


def test_telegram_project_manager_commands(client: TestClient, mock_telegram_send) -> None:
    headers = {"X-Telegram-Bot-Api-Secret-Token": "test-webhook-secret"}
    for idx, cmd in enumerate(["/projects", "/weekly", "/changelog"], start=1):
        res = client.post(
            "/webhooks/telegram",
            json={
                "update_id": 100 + idx,
                "message": {
                    "message_id": 100 + idx,
                    "from": {"id": 123456789, "is_bot": False, "first_name": "Owner"},
                    "chat": {"id": 123456789, "type": "private"},
                    "text": cmd,
                },
            },
            headers=headers,
        )
        assert res.status_code == 200
        assert res.json()["command"] == cmd
    assert mock_telegram_send.await_count == 3
