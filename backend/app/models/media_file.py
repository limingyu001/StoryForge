from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import CHAR, BigInteger, DateTime, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base

if TYPE_CHECKING:
    from app.models.project import Project


class MediaFile(Base):
    __tablename__ = "media_files"

    id: Mapped[str] = mapped_column(
        String(40),
        primary_key=True,
        default=lambda: f"media_{uuid.uuid4().hex[:12]}",
    )
    project_id: Mapped[str] = mapped_column(
        String(40),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    # Path is relative to storage/projects/{project_id}/ and is never exposed
    # through the public API. Agents resolve files through the backend/storage
    # service by media_id instead of relying on local paths.
    file_path: Mapped[str] = mapped_column(String(500), nullable=False)
    file_type: Mapped[str] = mapped_column(String(32), nullable=False, default="video")
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # SHA-256 of the stored bytes. Used to find an existing analysis of the
    # same video in another project; it is not a storage dedupe key.
    content_sha256: Mapped[str | None] = mapped_column(CHAR(64), index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    project: Mapped[Project] = relationship(back_populates="media_files")