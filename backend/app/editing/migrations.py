from __future__ import annotations

from app.editing.ids import new_id
from app.editing.schema import (
    CURRENT_SCHEMA_VERSION,
    EditingDocument,
    LastWrite,
    build_default_text_style,
)
from app.editing.time import utc_now_iso


def migrate_v1_0_to_v1_1(document: EditingDocument) -> EditingDocument:
    """Fill the P1 defaults without changing clips, timestamps or revisions.

    The document is expected to already have been parsed by the 1.1 models;
    P0 documents simply lack the P1 collections and settings values.
    """
    if document.schema_version != "1.0":
        return document

    migrated = document.model_copy(deep=True)
    migrated.schema_version = CURRENT_SCHEMA_VERSION

    style_ids = {style.id for style in migrated.text_styles}
    if not migrated.text_styles:
        style = build_default_text_style(migrated.settings.default_text_style_id)
        migrated.text_styles = [style]
        migrated.settings.default_text_style_id = style.id
    else:
        current_default = migrated.settings.default_text_style_id
        if current_default is None or current_default not in style_ids:
            if current_default:
                migrated.text_styles.append(build_default_text_style(current_default))
            migrated.settings.default_text_style_id = (
                current_default
                if current_default
                else migrated.text_styles[0].id
            )

    now = utc_now_iso()
    migrated.meta.revision += 1
    migrated.meta.updated_at = now
    migrated.meta.last_write = LastWrite(
        revision=migrated.meta.revision,
        transaction_id=new_id("txn"),
        idempotency_key=None,
        actor="system",
        result={"operation": "migrate_schema", "from": "1.0", "to": "1.1"},
    )
    return migrated