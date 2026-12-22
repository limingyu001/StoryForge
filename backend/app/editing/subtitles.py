from __future__ import annotations

from typing import Any

from app.core.exceptions import EditingNotFoundError, EditingValidationError
from app.editing.core import MutationResult, current_actor
from app.editing.ids import new_id
from app.editing.schema import (
    Provenance,
    TextItem,
    TextItemText,
    item_timeline_end_ms,
)
from app.editing.text_layout import (
    default_item_transform,
    normalize_style_position,
)
from app.editing.time import utc_now_iso
from app.models.project import Project
from app.schemas.editing import (
    GenerateSubtitlesRequest,
    UpdateTextStyleRequest,
)


class SubtitleMixin:

    def _replace_timeline_subtitle_items(self, document, sequence, cues, language):
        """Use the recognition intervals directly; never remap or split their text by time."""
        self._ensure_sequence_unlocked(sequence)
        style_id = document.settings.default_text_style_id
        if not style_id:
            raise EditingValidationError(["工程缺少默认文本样式"])
        self._find_style(document, style_id)
        deleted_ids = []
        for track in sequence.tracks:
            if track.type != "subtitle":
                continue
            dialogue = [
                item for item in track.items
                if item.kind == "text" and item.text.role == "subtitle"
            ]
            if dialogue:
                self._ensure_track_unlocked(track)
                ids = {item.id for item in dialogue}
                track.items = [item for item in track.items if item.id not in ids]
                deleted_ids.extend(item.id for item in dialogue)

        created: list[TextItem] = []
        if not cues:
            return created, deleted_ids
        target = next((
            track for track in sequence.tracks
            if track.type == "subtitle" and not track.state.locked
            and not track.state.hidden and not track.items
        ), None)
        if target is None:
            target = self._create_track(sequence, "subtitle")

        previous_end = 0
        for cue in cues:
            if cue.start_ms < previous_end or cue.end_ms <= cue.start_ms or not cue.text.strip():
                raise EditingValidationError(["剪后字幕时间戳无效或重叠"])
            previous_end = cue.end_ms
            now = utc_now_iso()
            item = TextItem(
                id=new_id("itm"), timeline_start_ms=cue.start_ms,
                duration_ms=cue.end_ms - cue.start_ms,
                text=TextItemText(
                    content=cue.text, role="subtitle", style_id=style_id,
                    language=language if language != "auto" else document.settings.language,
                ),
                transform=default_item_transform(
                    "subtitle", sequence.format.width, sequence.format.height,
                ),
                provenance=Provenance(created_by=current_actor(), rationale="时间线音频 VAD/ASR 字幕"),
                created_at=now, updated_at=now,
            )
            target.items.append(item)
            created.append(item)
        self._sort_track(target)
        return created, deleted_ids

    def generate_timeline_subtitles(
        self,
        db,
        project: Project,
        sequence_id: str,
        request: GenerateSubtitlesRequest,
        recognition,
    ) -> MutationResult:
        with self.store.lock(project.id):
            loaded, sequence, replay = self._begin_write(
                db,
                project,
                sequence_id,
                expected_revision=request.expected_revision,
                idempotency_key=request.idempotency_key,
            )
            if replay:
                return self._replay_result(loaded, sequence)
            if any(cue.end_ms > recognition.duration_ms for cue in recognition.cues):
                raise EditingValidationError(["剪后字幕超出音轨时长"])
            if not recognition.cues:
                warnings = list(recognition.warnings) or ["未识别到可用字幕，保留原字幕"]
                return MutationResult(
                    document=loaded.document,
                    sequence=sequence,
                    warnings=warnings,
                    idempotent_replay=False,
                )
            created, deleted_ids = self._replace_timeline_subtitle_items(
                loaded.document, sequence, recognition.cues, recognition.language
            )
            return self._finalize(
                loaded,
                sequence=sequence,
                bump_sequence=True,
                operation="generate_subtitles",
                summary=f"根据时间线音频生成 {len(created)} 条字幕",
                idempotency_key=request.idempotency_key,
                created_items=created,
                deleted_item_ids=deleted_ids,
                warnings_extra=list(recognition.warnings),
                change_extra={"recognition_status": recognition.status},
            )

    def _apply_text_style(self, document, style_id: str, request):
        style = self._find_style(document, style_id)
        if request.name is not None:
            style.name = request.name
        if request.font is not None:
            style.font = request.font.model_copy(deep=True)
        if request.fill is not None:
            style.fill = request.fill.model_copy(deep=True)
        if request.stroke is not None:
            style.stroke = request.stroke.model_copy(deep=True)
        if request.shadow is not None:
            style.shadow = request.shadow.model_copy(deep=True)
        if request.background is not None:
            style.background = request.background.model_copy(deep=True)
        if request.position is not None:
            style.position = request.position.model_copy(deep=True)
        normalize_style_position(style)
        if request.alignment is not None:
            style.alignment = request.alignment
        if request.line_height is not None:
            style.line_height = request.line_height
        if request.max_chars_per_line is not None:
            style.max_chars_per_line = request.max_chars_per_line
        if request.safe_area is not None:
            style.safe_area = request.safe_area.model_copy(deep=True)
        if "animation" in request.model_fields_set:
            style.animation = (
                request.animation.model_copy(deep=True)
                if request.animation is not None
                else None
            )
        return style

    def update_text_style(
        self,
        db,
        project: Project,
        style_id: str,
        request: UpdateTextStyleRequest,
    ):
        with self.store.lock(project.id):
            loaded, replay = self._begin_document_write(
                db,
                project,
                expected_revision=request.expected_revision,
                idempotency_key=request.idempotency_key,
            )
            style = self._find_style(loaded.document, style_id)
            if replay:
                return self._replay_result(
                    loaded, payload=style.model_dump(mode="json")
                )
            style = self._apply_text_style(
                loaded.document, style_id, request
            )
            return self._finalize(
                loaded,
                operation="update_text_style",
                summary=f"修改文本样式 {style.id}",
                idempotency_key=request.idempotency_key,
                payload=style.model_dump(mode="json"),
                change_extra={"text_style_id": style.id},
            )

    def speech_intervals(
        self,
        db,
        project: Project,
        sequence_id: str,
        *,
        source: str = "subtitle",
    ) -> dict[str, Any]:
        """Read-only speech map used by the workbench and future ducking."""
        from app.editing.speech import collect_speech_intervals

        loaded = self.ensure_document(db, project)
        sequence = self._find_sequence(loaded.document, sequence_id)
        intervals, warnings = collect_speech_intervals(
            sequence, loaded.document
        )
        return {
            "source": "subtitle",
            "intervals": [
                {"start_ms": start, "end_ms": end}
                for start, end in intervals
            ],
            "warnings": warnings,
        }

    def export_srt(
        self,
        db,
        project: Project,
        sequence_id: str,
        *,
        track_id: str | None = None,
    ) -> dict[str, Any]:
        loaded = self.ensure_document(db, project)
        sequence = self._find_sequence(loaded.document, sequence_id)
        track = (
            self._find_track(sequence, track_id)
            if track_id is not None
            else next(
                (item for item in sequence.tracks if item.type == "subtitle"),
                None,
            )
        )
        if track is None:
            raise EditingNotFoundError("track", "subtitle")
        items = sorted(
            (item for item in track.items if item.kind == "text" and item.enabled),
            key=lambda item: (item.timeline_start_ms, item.id),
        )
        warnings: list[str] = []
        if not items:
            warnings.append("字幕轨为空，导出文件没有内容")
        blocks = []
        for index, item in enumerate(items, start=1):
            start = item.timeline_start_ms
            end = item_timeline_end_ms(item)
            blocks.append(
                f"{index}\n{_srt_time(start)} --> {_srt_time(end)}\n{item.text.content}\n"
            )
        return {
            "content": "\n".join(blocks),
            "warnings": warnings,
            "filename": f"{sequence.name}.srt",
        }


def _srt_time(ms: int) -> str:
    safe = max(0, int(ms))
    hours = safe // 3_600_000
    minutes = (safe % 3_600_000) // 60_000
    seconds = (safe % 60_000) // 1000
    millis = safe % 1000
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"
