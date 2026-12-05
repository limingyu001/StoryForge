from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


def generate_session_id() -> str:
    return f"dsn_{uuid.uuid4().hex[:12]}"


def generate_message_id() -> str:
    return f"msg_{uuid.uuid4().hex[:12]}"


def generate_artifact_id() -> str:
    return f"art_{uuid.uuid4().hex[:12]}"


class DirectorSession(Base):
    """One conversation attached to a completed director plan.

    A project has at most one *active* session in normal use; older sessions
    are archived when the user regenerates the whole plan.
    """

    __tablename__ = "director_sessions"

    id: Mapped[str] = mapped_column(
        String(40), primary_key=True, default=generate_session_id
    )
    project_id: Mapped[str] = mapped_column(
        String(40),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    plan_job_id: Mapped[str] = mapped_column(
        String(40),
        ForeignKey("director_jobs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="active", index=True
    )
    active_plan_revision: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1
    )
    session_state_json: Mapped[str] = mapped_column(
        Text, nullable=False, default="{}"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    __table_args__ = (
        Index("ix_director_sessions_project_status", "project_id", "status"),
    )


class DirectorMessage(Base):
    __tablename__ = "director_messages"

    id: Mapped[str] = mapped_column(
        String(40), primary_key=True, default=generate_message_id
    )
    session_id: Mapped[str] = mapped_column(
        String(40),
        ForeignKey("director_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    structured_json: Mapped[str] = mapped_column(
        Text, nullable=False, default="{}"
    )
    artifact_ids_json: Mapped[str] = mapped_column(
        Text, nullable=False, default="[]"
    )
    client_message_id: Mapped[str | None] = mapped_column(
        String(64), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "session_id",
            "client_message_id",
            name="uq_director_message_client_id",
        ),
        Index("ix_director_messages_session_created", "session_id", "created_at"),
    )


class DirectorArtifact(Base):
    """A storyboard revision or a detail edit instruction."""

    __tablename__ = "director_artifacts"

    id: Mapped[str] = mapped_column(
        String(40), primary_key=True, default=generate_artifact_id
    )
    session_id: Mapped[str] = mapped_column(
        String(40),
        ForeignKey("director_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    project_id: Mapped[str] = mapped_column(
        String(40),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="draft", index=True
    )
    base_plan_revision: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1
    )
    base_editing_revision: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    payload_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    report_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    human_summary: Mapped[str] = mapped_column(
        String(512), nullable=False, default=""
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
    applied_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (
        Index(
            "ix_director_artifacts_session_status", "session_id", "status"
        ),
        Index(
            "ix_director_artifacts_project_created", "project_id", "created_at"
        ),
    )