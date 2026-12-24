from dataclasses import dataclass
import logging

import httpx

from app.config import get_settings

logger = logging.getLogger(__name__)


class GitHubFetchError(RuntimeError):
    pass


@dataclass(frozen=True)
class GitHubItem:
    repo: str
    number: int
    title: str
    kind: str  # "issue" | "pr"
    url: str
    updated_at: str


def filter_issues_excluding_prs(raw_issues: list[dict], repo: str) -> list[GitHubItem]:
    """GitHub's /issues endpoint also returns pull requests; exclude them to avoid double counting."""
    items: list[GitHubItem] = []
    for entry in raw_issues:
        if "pull_request" in entry:
            continue
        items.append(
            GitHubItem(
                repo=repo,
                number=int(entry["number"]),
                title=str(entry.get("title", "")).strip(),
                kind="issue",
                url=str(entry.get("html_url", "")),
                updated_at=str(entry.get("updated_at", "")),
            )
        )
    return items


async def fetch_open_github_items(
    *,
    token: str | None = None,
    repos: list[str] | None = None,
) -> tuple[list[GitHubItem], list[GitHubItem]]:
    """Fetch open issues and open PRs separately from configured GitHub repos (read-only)."""
    settings = get_settings()
    resolved_token = token if token is not None else settings.github_token
    resolved_repos = repos if repos is not None else settings.github_repos_list

    if not resolved_token:
        raise GitHubFetchError("GitHub token is not configured.")
    if not resolved_repos:
        return [], []

    headers = {
        "Authorization": f"Bearer {resolved_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    issues: list[GitHubItem] = []
    pull_requests: list[GitHubItem] = []

    async with httpx.AsyncClient(timeout=15.0, headers=headers) as client:
        for repo in resolved_repos:
            issues_resp = await client.get(
                f"https://api.github.com/repos/{repo}/issues",
                params={"state": "open", "per_page": 30},
            )
            if issues_resp.status_code in (401, 403):
                raise GitHubFetchError(f"GitHub auth failed ({issues_resp.status_code}) — check or rotate token.")
            issues_resp.raise_for_status()
            issues.extend(filter_issues_excluding_prs(issues_resp.json(), repo))

            pulls_resp = await client.get(
                f"https://api.github.com/repos/{repo}/pulls",
                params={"state": "open", "per_page": 30},
            )
            if pulls_resp.status_code in (401, 403):
                raise GitHubFetchError(f"GitHub auth failed ({pulls_resp.status_code}) — check or rotate token.")
            pulls_resp.raise_for_status()
            for pr in pulls_resp.json():
                pull_requests.append(
                    GitHubItem(
                        repo=repo,
                        number=int(pr["number"]),
                        title=str(pr.get("title", "")).strip(),
                        kind="pr",
                        url=str(pr.get("html_url", "")),
                        updated_at=str(pr.get("updated_at", "")),
                    )
                )

    return issues, pull_requests
