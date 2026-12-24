from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class ProjectRepository(Base, TimestampMixin):
    """Links a GitHub repository to a Project.

    Uses GitHub's immutable numeric repo_id so a renamed repository stays linked.
    """

    __tablename__ = "project_repositories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
    )
    github_repo_id: Mapped[int | None] = mapped_column(BigInteger, unique=True, nullable=True)
    full_name: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)  # e.g. owner/repo
    default_branch: Mapped[str] = mapped_column(String(100), nullable=False, default="main")
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
