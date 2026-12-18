from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import (
    EditingAnalysisNotReadyError,
    EditingNotFoundError,
    EditingTranscriptExistsError,
    EditingValidationError,
)
from app.editing.core import current_actor
from app.editing.ids import new_id
from app.editing.speed import timeline_local_ms
from app.editing.schema import (
    Provenance,
    TextItem,
    TextItemText,
    TextSourceRef,
    Transcript,
    TranscriptSegment,
    item_timeline_end_ms,
)
from app.editing.text_layout import (
    default_item_transform,
    normalize_style_position,
)
from app.editing.time import utc_now_iso
from app.models.analysis import AnalysisDocument, AnalysisRun
from app.models.project import Project
from app.schemas.editing import (
    GenerateSubtitlesRequest,
    ImportTranscriptRequest,
    UpdateSegmentRequest,
    UpdateTextStyleRequest,
)


class SubtitleMixin:
    def _find_transcript(self, document, transcript_id: str) -> Transcript:
        transcript = next(
            (item for item in document.transcripts if item.id == transcript_id),
            None,
        )
        if transcript is None:
            raise EditingNotFoundError("transcript", transcript_id)
        return transcript

    @staticmethod
    def _find_segment(transcript: Transcript, segment_id: str) -> TranscriptSegment:
        segment = next(
            (item for item in transcript.segments if item.id == segment_id), None
        )
        if segment is None:
            raise EditingNotFoundError("transcript", segment_id)
        return segment

    def _import_transcript_into(
        self,
        db: Session,
        document,
        asset_id: str,
        *,
        force: bool,
    ) -> tuple[Transcript, list[str]]:
        """Add/refresh a transcript in ``document`` from analysis utterances.

        Shared by the formal write path and the draft path; only in-memory
        document mutation happens here.
        """

        asset = self._find_asset(document, asset_id)
        existing = next(
            (
                item
                for item in document.transcripts
                if item.asset_id == asset.id
            ),
            None,
        )
        if existing is not None and not force:
            raise EditingTranscriptExistsError(existing.id)

        if not asset.source.media_id:
            raise EditingAnalysisNotReadyError("素材没有对应的媒体记录")
        run = db.scalar(
            select(AnalysisRun)
            .where(
                AnalysisRun.media_id == asset.source.media_id,
                AnalysisRun.is_active.is_(True),
            )
            .order_by(AnalysisRun.created_at.desc())
        )
        if run is None or run.index_status != "ready":
            raise EditingAnalysisNotReadyError()
        detail = db.scalar(
            select(AnalysisDocument).where(
                AnalysisDocument.run_id == run.id,
                AnalysisDocument.kind == "detail",
            )
        )
        payload = detail.payload if detail is not None else None
        utterances = []
        if isinstance(payload, dict):
            utterances = (
                payload.get("dimensions", {})
                .get("speech", {})
                .get("utterances", [])
            )

        segments: list[TranscriptSegment] = []
        for utterance in utterances if isinstance(utterances, list) else []:
            if not isinstance(utterance, dict) or utterance.get("status") != "ok":
                continue
            span = utterance.get("span") or {}
            start = span.get("start_ms")
            end = span.get("end_ms")
            text = utterance.get("text")
            if not isinstance(start, int) or not isinstance(end, int) or end <= start:
                continue
            if not isinstance(text, str) or not text.strip():
                continue
            segments.append(
                TranscriptSegment(
                    id=new_id("tseg"),
                    start_ms=start,
                    end_ms=end,
                    text=text,
                    speaker=utterance.get("speaker"),
                    confidence=utterance.get("confidence"),
                    analysis_utterance_id=utterance.get("utterance_id"),
                )
            )

        now = utc_now_iso()
        warnings: list[str] = []
        if not segments:
            warnings.append("这次分析里没有可用的语音句段")
        if existing is None:
            transcript = Transcript(
                id=new_id("trs"),
                asset_id=asset.id,
                language=asset_analysis_language(document, asset.id),
                source="analysis",
                analysis_run_id=run.id,
                revision=1,
                segments=segments,
                created_at=now,
                updated_at=now,
            )
            document.transcripts.append(transcript)
        else:
            transcript = existing
            if any(
                item.kind == "text"
                and item.text.source_ref is not None
                and item.text.source_ref.transcript_id == transcript.id
                for sequence in document.sequences
                for track in sequence.tracks
                for item in track.items
            ):
                warnings.append("已有字幕引用这份转录，覆盖后引用会变成软引用")
            transcript.analysis_run_id = run.id
            transcript.segments = segments
            transcript.source = "analysis"
            transcript.revision += 1
            transcript.updated_at = now
        return transcript, warnings

    def import_transcript(
        self,
        db: Session,
        project: Project,
        asset_id: str,
        request: ImportTranscriptRequest,
    ):
        with self.store.lock(project.id):
            loaded, replay = self._begin_document_write(
                db,
                project,
                expected_revision=request.expected_revision,
                idempotency_key=request.idempotency_key,
            )
            if replay:
                existing = next(
                    (
                        item
                        for item in loaded.document.transcripts
                        if item.asset_id == asset_id
                    ),
                    None,
                )
                return self._replay_result(
                    loaded,
                    payload=(
                        existing.model_dump(mode="json")
                        if existing is not None
                        else {}
                    ),
                )
            transcript, warnings = self._import_transcript_into(
                db, loaded.document, asset_id, force=request.force
            )
            return self._finalize(
                loaded,
                operation="import_transcript",
                summary=f"导入转录 {transcript.id}",
                idempotency_key=request.idempotency_key,
                payload=transcript.model_dump(mode="json"),
                warnings_extra=warnings,
                change_extra={
                    "transcript_id": transcript.id,
                    "transcript_revision": transcript.revision,
                },
            )

    def update_segment(
        self,
        db,
        project: Project,
        transcript_id: str,
        segment_id: str,
        request: UpdateSegmentRequest,
    ):
        with self.store.lock(project.id):
            loaded, replay = self._begin_any_write(
                db, project, idempotency_key=request.idempotency_key
            )
            transcript = self._find_transcript(loaded.document, transcript_id)
            segment = self._find_segment(transcript, segment_id)
            if replay:
                return self._replay_result(
                    loaded, payload=transcript.model_dump(mode="json")
                )
            if transcript.revision != request.expected_revision:
                self._raise_conflict(
                    loaded,
                    expected=request.expected_revision,
                    current=transcript.revision,
                    target_kind="transcript",
                    target_id=transcript.id,
                )
            if request.text is not None:
                segment.text = request.text
            if request.start_ms is not None:
                segment.start_ms = request.start_ms
            if request.end_ms is not None:
                segment.end_ms = request.end_ms
            if request.speaker is not None:
                segment.speaker = request.speaker
            if segment.end_ms <= segment.start_ms:
                raise EditingValidationError(["转录句段 end_ms 必须大于 start_ms"])
            transcript.revision += 1
            transcript.updated_at = utc_now_iso()
            return self._finalize(
                loaded,
                operation="update_transcript_segment",
                summary=f"修改转录句段 {segment.id}",
                idempotency_key=request.idempotency_key,
                payload=transcript.model_dump(mode="json"),
                change_extra={
                    "transcript_id": transcript.id,
                    "transcript_revision": transcript.revision,
                },
            )

    def _generate_subtitle_items(
        self,
        document,
        sequence,
        request: GenerateSubtitlesRequest,
    ) -> tuple[Transcript, list[TextItem], list[str], list[str]]:
        """Compile transcript segments into subtitle items in memory."""

        self._ensure_sequence_unlocked(sequence)
        transcript = self._find_transcript(document, request.transcript_id)
        track = self._resolve_subtitle_track(sequence, request.track_id)
        self._ensure_track_unlocked(track)
        if request.max_duration_ms < request.min_duration_ms:
            raise EditingValidationError(["max_duration_ms 不能小于 min_duration_ms"])
        style_id = document.settings.default_text_style_id
        if not style_id:
            raise EditingValidationError(["工程缺少默认文本样式"])
        self._find_style(document, style_id)

        deleted_ids: list[str] = []
        if request.replace:
            keep = []
            for item in track.items:
                if (
                    item.kind == "text"
                    and item.text.source_ref is not None
                    and item.text.source_ref.transcript_id == transcript.id
                ):
                    deleted_ids.append(item.id)
                else:
                    keep.append(item)
            track.items = keep

        warnings: list[str] = []
        created: list[TextItem] = []
        media_clips = [
            item
            for track in sequence.tracks
            if track.type in {"video", "audio"}
            for item in track.items
            if item.kind == "clip" and item.enabled
        ]
        source_clips = sorted(
            (item for item in media_clips if item.source.asset_id == transcript.asset_id),
            key=lambda item: item.timeline_start_ms,
        )
        skipped = 0
        for segment in transcript.segments:
            chunks = _split_subtitle_text(segment.text, request.max_chars)
            if not chunks:
                continue
            # A transcript segment has no word timing at a cut boundary.
            # Only place it where one retained clip contains the whole segment.
            clip = next(
                (
                    item
                    for item in source_clips
                    if item.source.in_ms <= segment.start_ms
                    and segment.end_ms <= item.source.out_ms
                ),
                None,
            )
            if clip is None and media_clips:
                skipped += 1
                continue
            total_chars = sum(len(chunk) for chunk in chunks) or 1
            segment_duration = segment.end_ms - segment.start_ms
            cursor = 0
            for index, chunk in enumerate(chunks):
                raw = segment_duration * len(chunk) / total_chars
                duration = int(
                    max(
                        request.min_duration_ms,
                        min(request.max_duration_ms, round(raw)),
                    )
                )
                remaining = segment_duration - cursor
                if remaining <= 0:
                    break
                if index == len(chunks) - 1:
                    duration = max(1, remaining)
                duration = min(duration, remaining)
                source_start = segment.start_ms + cursor
                source_end = min(segment.end_ms, source_start + duration)
                if source_end <= source_start:
                    break
                cursor += duration + request.gap_ms
                start, end = source_start, source_end
                if clip is not None:
                    start = clip.timeline_start_ms + round(
                        timeline_local_ms(clip, source_start)
                    )
                    end = clip.timeline_start_ms + round(
                        timeline_local_ms(clip, source_end)
                    )
                timeline_start = _snap_to_frame(start, sequence.format.fps)
                timeline_end = _snap_to_frame(end, sequence.format.fps)
                if clip is not None:
                    timeline_start = max(timeline_start, clip.timeline_start_ms)
                    timeline_end = min(timeline_end, item_timeline_end_ms(clip))
                elif timeline_end <= timeline_start:
                    timeline_end = timeline_start + max(1, round(1000 / sequence.format.fps))
                if timeline_end <= timeline_start:
                    continue
                now = utc_now_iso()
                item = TextItem(
                    id=new_id("itm"),
                    kind="text",
                    name=None,
                    timeline_start_ms=max(0, timeline_start),
                    duration_ms=timeline_end - timeline_start,
                    speed=1.0,
                    enabled=True,
                    text=TextItemText(
                        content=chunk,
                        role="subtitle",
                        style_id=style_id,
                        language=transcript.language,
                        speaker=segment.speaker,
                        source_ref=TextSourceRef(
                            transcript_id=transcript.id,
                            segment_id=segment.id,
                        ),
                    ),
                    transform=default_item_transform(
                        "subtitle",
                        sequence.format.width,
                        sequence.format.height,
                    ),
                    linked_group_id=None,
                    shot_id=None,
                    effects=[],
                    provenance=Provenance(
                        created_by=current_actor(),
                        rationale="根据转录生成",
                    ),
                    created_at=now,
                    updated_at=now,
                )
                created.append(item)
        if skipped:
            warnings.append(f"跳过 {skipped} 条转录句段，保留片段未包含完整台词")
        if not created and not deleted_ids:
            warnings.append("转录里没有可生成字幕的句段")
        track.items.extend(created)
        self._sort_track(track)
        return transcript, created, deleted_ids, warnings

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
                provenance=Provenance(created_by=current_actor(), rationale="剪后时间线 VAD/ASR"),
                created_at=now, updated_at=now,
            )
            target.items.append(item)
            created.append(item)
        self._sort_track(target)
        return created, deleted_ids

    def generate_subtitles(
        self,
        db,
        project: Project,
        sequence_id: str,
        request: GenerateSubtitlesRequest,
    ):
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
            transcript, created, deleted_ids, warnings = (
                self._generate_subtitle_items(
                    loaded.document, sequence, request
                )
            )
            return self._finalize(
                loaded,
                sequence=sequence,
                bump_sequence=True,
                operation="generate_subtitles",
                summary=f"从转录 {transcript.id} 生成 {len(created)} 条字幕",
                idempotency_key=request.idempotency_key,
                created_items=created,
                deleted_item_ids=deleted_ids,
                warnings_extra=warnings,
                change_extra={"transcript_id": transcript.id},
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


def asset_analysis_language(document, asset_id: str) -> str:
    return document.settings.language


def _split_subtitle_text(text: str, max_chars: int) -> list[str]:
    text = " ".join(text.split())
    if not text:
        return []
    chunks: list[str] = []
    buffer = ""
    punctuation = "。！？；，、,.!?;"
    for char in text:
        buffer += char
        if len(buffer) >= max_chars or char in punctuation:
            chunk = buffer.strip()
            if chunk:
                chunks.append(chunk)
            buffer = ""
    if buffer.strip():
        chunks.append(buffer.strip())
    return chunks


def _snap_to_frame(ms: int, fps: int) -> int:
    if fps <= 0:
        return max(0, int(ms))
    frame = round(ms * fps / 1000)
    return max(0, int(round(frame * 1000 / fps)))


def _srt_time(ms: int) -> str:
    safe = max(0, int(ms))
    hours = safe // 3_600_000
    minutes = (safe % 3_600_000) // 60_000
    seconds = (safe % 60_000) // 1000
    millis = safe % 1000
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"
