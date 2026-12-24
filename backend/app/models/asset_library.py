from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    CHAR,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class LibraryAsset(Base):
    """One entry of the upstream asset index, stored locally for hybrid search."""

    __tablename__ = "library_assets"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False, default="file")
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    tags_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    format: Mapped[str | None] = mapped_column(String(20))
    mime_type: Mapped[str | None] = mapped_column(String(120))
    size: Mapped[int | None] = mapped_column(Integer)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    manifest_id: Mapped[str | None] = mapped_column(String(120))
    manifest_category: Mapped[str | None] = mapped_column(String(80))
    extra_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    structured_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    search_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    content_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    raw_json: Mapped[str] = mapped_column(Text, nullable=False)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class LibraryAssetVector(Base):
    """Cached embedding for one library asset under the current model config."""

    __tablename__ = "library_asset_vectors"

    asset_id: Mapped[str] = mapped_column(
        String(80),
        ForeignKey("library_assets.id", ondelete="CASCADE"),
        primary_key=True,
    )
    config_signature: Mapped[str] = mapped_column(CHAR(64), nullable=False, index=True)
    model: Mapped[str] = mapped_column(String(120), nullable=False)
    dim: Mapped[int] = mapped_column(Integer, nullable=False)
    text_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    embedding: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class LibraryAssetUsage(Base):
    """Cross-project usage history; one row per (asset, project)."""

    __tablename__ = "library_asset_usage"
    __table_args__ = (
        UniqueConstraint(
            "library_asset_id",
            "project_id",
            name="uq_library_usage_asset_project",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    library_asset_id: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    project_id: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    asset_type: Mapped[str | None] = mapped_column(String(40))
    used_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class LibraryType(Base):
    __tablename__ = "library_types"

    type: Mapped[str] = mapped_column(String(40), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    supported_kinds_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    allowed_formats_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    preview_type: Mapped[str | None] = mapped_column(String(40))
    manifest_kind: Mapped[str | None] = mapped_column(String(40))
    manifest_schema_id: Mapped[str | None] = mapped_column(String(120))
    raw_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LibrarySyncMeta(Base):
    __tablename__ = "library_sync_meta"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    base_url: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    generated_at: Mapped[str | None] = mapped_column(String(80))


LIBRARY_TABLES = (
    LibraryAsset.__table__,
    LibraryAssetVector.__table__,
    LibraryAssetUsage.__table__,
    LibraryType.__table__,
    LibrarySyncMeta.__table__,
)
