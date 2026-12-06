from __future__ import annotations

from app.core.exceptions import EditingValidationError
from app.editing.schema import EditingFont
from app.editing.time import utc_now_iso
from app.models.project import Project


class FontMixin:
    """Project font resources imported from the online font library."""

    def add_font(
        self,
        db,
        project: Project,
        font: EditingFont,
        *,
        expected_revision: int | None = None,
        idempotency_key: str | None = None,
    ):
        library_id = (
            font.library.asset_id if font.library is not None else None
        )
        if not library_id:
            raise EditingValidationError(["字体缺少 library asset_id"])

        with self.store.lock(project.id):
            loaded, replay = self._begin_document_write(
                db,
                project,
                expected_revision=expected_revision,
                idempotency_key=idempotency_key,
            )
            if replay:
                return self._replay_result(loaded)

            document = loaded.document
            existing = next(
                (
                    item
                    for item in document.fonts
                    if item.library is not None
                    and item.library.asset_id == library_id
                ),
                None,
            )
            if existing is not None:
                return self._replay_result(
                    loaded,
                    payload={
                        "font_id": existing.id,
                        "library_asset_id": library_id,
                        "already_imported": True,
                    },
                )

            if any(item.id == font.id for item in document.fonts):
                raise EditingValidationError([f"字体 ID 已存在：{font.id}"])

            now = utc_now_iso()
            font.created_at = now
            font.updated_at = now
            document.fonts.append(font)

            return self._finalize(
                loaded,
                operation="import_library_font",
                summary=f"导入字体 {font.name}",
                idempotency_key=idempotency_key,
                payload={
                    "font_id": font.id,
                    "library_asset_id": library_id,
                    "already_imported": False,
                },
                change_extra={"font_id": font.id},
            )