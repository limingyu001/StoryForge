from __future__ import annotations

import uuid
from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base

if TYPE_CHECKING:
    from app.models.media_file import MediaFile


class ProjectStatus(str, Enum):
    CREATED = "created"
    UPLOADED = "uploaded"
    ANALYZING = "analyzing"
    ANALYZED = "analyzed"
    EDITING = "editing"
    RENDERING = "rendering"
    COMPLETED = "completed"
    FAILED = "failed"


class ProjectOrientation(str, Enum):
    LANDSCAPE = "landscape"
    PORTRAIT = "portrait"
    SQUARE = "square"


def generate_project_id() -> str:
    return f"project_{uuid.uuid4().hex[:12]}"


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=generate_project_id)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=ProjectStatus.CREATED.value,
        index=True,
    )
    orientation: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default=ProjectOrientation.LANDSCAPE.value,
        server_default=ProjectOrientation.LANDSCAPE.value,
    )
    # Optional user lock for the director's authoring mode. ``None`` lets the
    # director choose between a beat storyboard and a precise shotsList per
    # turn; when set, the project always uses that mode for new cuts.
    agent_mode: Mapped[str | None] = mapped_column(
        String(16), nullable=True, default=None
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    media_files: Mapped[list[MediaFile]] = relationship(
        back_populates="project",
        cascade="all, delete-orphan",
        order_by="MediaFile.created_at",
        lazy="selectin",
    )