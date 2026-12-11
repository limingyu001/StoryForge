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
    migrated.schema_version = "1.1"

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


def _stamp_migration(
    document: EditingDocument, from_version: str, to_version: str
) -> EditingDocument:
    """Bump the schema and write a system migration marker."""
    migrated = document.model_copy(deep=True)
    migrated.schema_version = to_version
    now = utc_now_iso()
    migrated.meta.revision += 1
    migrated.meta.updated_at = now
    migrated.meta.last_write = LastWrite(
        revision=migrated.meta.revision,
        transaction_id=new_id("txn"),
        idempotency_key=None,
        actor="system",
        result={
            "operation": "migrate_schema",
            "from": from_version,
            "to": to_version,
        },
    )
    return migrated


def migrate_v1_1_to_v1_2(document: EditingDocument) -> EditingDocument:
    """Stamp the 1.2 schema. New transform/style fields default on read."""
    if document.schema_version != "1.1":
        return document
    return _stamp_migration(document, "1.1", "1.2")


def migrate_v1_2_to_v1_3(document: EditingDocument) -> EditingDocument:
    """Stamp the 1.3 schema. Blend modes and speed curves default on read."""
    if document.schema_version != "1.2":
        return document
    return _stamp_migration(document, "1.2", "1.3")


def migrate_v1_3_to_v1_4(document: EditingDocument) -> EditingDocument:
    """Stamp the 1.4 schema.

    Library provenance and project fonts default on read, so existing assets
    and text styles keep their current behaviour.
    """
    if document.schema_version != "1.3":
        return document
    return _stamp_migration(document, "1.3", "1.4")


def migrate_v1_4_to_v1_5(document: EditingDocument) -> EditingDocument:
    """Stamp the 1.5 schema: overlay tracks and art-text items."""
    if document.schema_version != "1.4":
        return document
    return _stamp_migration(document, "1.4", "1.5")


def migrate_v1_5_to_v1_6(document: EditingDocument) -> EditingDocument:
    """Stamp the 1.6 schema.

    Audio fades/envelopes and text animation default on read, so existing
    clips and styles keep their current playback behaviour.
    """
    if document.schema_version != "1.5":
        return document
    return _stamp_migration(document, "1.5", "1.6")


def migrate_v1_6_to_v1_7(document: EditingDocument) -> EditingDocument:
    """Stamp the 1.7 schema.

    ``Storyboard.mode``/``beats`` and item ``beat_id`` default on read, so
    existing shot-mode storyboards keep their data and behaviour unchanged.
    """
    if document.schema_version != "1.6":
        return document
    return _stamp_migration(document, "1.6", CURRENT_SCHEMA_VERSION)


def migrate_document(document: EditingDocument) -> EditingDocument:
    """Run the version chain; returns the document unchanged when current."""
    migrated = document
    if migrated.schema_version == "1.0":
        migrated = migrate_v1_0_to_v1_1(migrated)
    if migrated.schema_version == "1.1":
        migrated = migrate_v1_1_to_v1_2(migrated)
    if migrated.schema_version == "1.2":
        migrated = migrate_v1_2_to_v1_3(migrated)
    if migrated.schema_version == "1.3":
        migrated = migrate_v1_3_to_v1_4(migrated)
    if migrated.schema_version == "1.4":
        migrated = migrate_v1_4_to_v1_5(migrated)
    if migrated.schema_version == "1.5":
        migrated = migrate_v1_5_to_v1_6(migrated)
    if migrated.schema_version == "1.6":
        migrated = migrate_v1_6_to_v1_7(migrated)
    return migrated