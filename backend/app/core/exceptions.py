class StoryForgeError(Exception):
    """Base class for expected domain errors."""


class ProjectNotFoundError(StoryForgeError):
    def __init__(self, project_id: str) -> None:
        super().__init__(f"项目 {project_id} 不存在")
        self.project_id = project_id


class MediaNotFoundError(StoryForgeError):
    def __init__(self, media_id: str) -> None:
        super().__init__(f"素材 {media_id} 不存在")
        self.media_id = media_id


class UnsupportedMediaTypeError(StoryForgeError):
    """Raised when an upload is not an accepted video file."""


class UploadTooLargeError(StoryForgeError):
    """Raised when an upload exceeds MAX_UPLOAD_SIZE_MB."""


class StorageError(StoryForgeError):
    """Raised for invalid or unavailable storage paths."""


class AssetLibraryError(StoryForgeError):
    """Base class for online asset library failures with a stable API code."""

    code = "ASSET_LIBRARY_ERROR"
    http_status = 502

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message

    def to_detail(self) -> dict:
        return {"code": self.code, "message": self.message}


class AssetLibraryNotConfiguredError(AssetLibraryError):
    code = "ASSET_LIBRARY_NOT_CONFIGURED"
    http_status = 503

    def __init__(self) -> None:
        super().__init__("在线素材库尚未配置，请在「设置 → 在线素材库」填写素材库地址和 AI Agent Key")


class AssetLibraryBaseUrlNotConfiguredError(AssetLibraryError):
    code = "ASSET_LIBRARY_BASE_URL_NOT_CONFIGURED"
    http_status = 503

    def __init__(self) -> None:
        super().__init__("在线素材库地址尚未配置，请在「设置 → 在线素材库」填写素材库地址")


class AssetLibraryAgentKeyNotConfiguredError(AssetLibraryError):
    code = "ASSET_LIBRARY_AGENT_KEY_NOT_CONFIGURED"
    http_status = 503

    def __init__(self) -> None:
        super().__init__("在线素材库 AI Agent Key 尚未配置，请在「设置 → 在线素材库」填写 Agent Key")


class AssetLibraryAuthError(AssetLibraryError):
    code = "ASSET_LIBRARY_AUTH_FAILED"
    http_status = 502

    def __init__(self) -> None:
        super().__init__("在线素材库 AI Agent Key 认证失败，请在「设置 → 在线素材库」检查 Agent Key")


class AssetLibraryUnavailableError(AssetLibraryError):
    code = "ASSET_LIBRARY_UNAVAILABLE"
    http_status = 502

    def __init__(self, message: str = "在线素材库暂时不可用") -> None:
        super().__init__(message)


class AssetLibraryTimeoutError(AssetLibraryUnavailableError):
    """The caller's overall import budget ran out mid-download.

    ``httpx`` timeouts are per socket operation, so a slow-drip upstream can
    feed one chunk every few seconds forever. The agent sets a wall-clock
    deadline around a whole import; the client checks it between requests and
    between chunks so one material cannot freeze a turn for minutes.
    """

    code = "ASSET_LIBRARY_TIMEOUT"

    def __init__(self, message: str = "在线素材库导入超时") -> None:
        super().__init__(message)


class AssetLibraryNotFoundError(AssetLibraryError):
    code = "ASSET_LIBRARY_ASSET_NOT_FOUND"
    http_status = 404

    def __init__(self, asset_id: str) -> None:
        super().__init__(f"在线素材 {asset_id} 不存在")
        self.asset_id = asset_id


class AssetLibraryUnsupportedError(AssetLibraryError):
    code = "ASSET_LIBRARY_UNSUPPORTED"
    http_status = 422


class AssetLibraryInvalidContentError(AssetLibraryError):
    code = "ASSET_LIBRARY_INVALID_CONTENT"
    http_status = 415


class AssetLibraryTooLargeError(AssetLibraryError):
    code = "ASSET_LIBRARY_TOO_LARGE"
    http_status = 413


class AnalysisNotFoundError(StoryForgeError):
    def __init__(self, run_id: str) -> None:
        super().__init__(f"分析任务 {run_id} 不存在")
        self.run_id = run_id


class AnalysisConflictError(StoryForgeError):
    """Raised when a run cannot be started or rebuilt in the current state."""


# --- Editing workspace ----------------------------------------------------


class EditingError(StoryForgeError):
    """Base class for editing workspace errors with a stable API code."""

    code = "EDITING_ERROR"
    http_status = 500

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message

    def to_detail(self) -> dict:
        return {"code": self.code, "message": self.message}


class EditingDocumentUnrecoverableError(EditingError):
    code = "EDITING_DOC_UNRECOVERABLE"
    http_status = 500

    def __init__(self) -> None:
        super().__init__("工程文件损坏，且备份也无法恢复")


class EditingDocumentTooLargeError(EditingError):
    code = "EDITING_DOC_TOO_LARGE"
    http_status = 500

    def __init__(self, size_bytes: int, limit_bytes: int) -> None:
        super().__init__(
            f"工程文件过大（{size_bytes} 字节，上限 {limit_bytes} 字节）"
        )
        self.size_bytes = size_bytes
        self.limit_bytes = limit_bytes


class EditingUnsupportedSchemaError(EditingError):
    code = "EDITING_UNSUPPORTED_SCHEMA"
    http_status = 500

    def __init__(self, schema_version: str | None) -> None:
        super().__init__(f"不支持的工程文件版本：{schema_version or '未知'}")


class EditingValidationError(EditingError):
    code = "EDITING_VALIDATION_FAILED"
    http_status = 422

    def __init__(self, issues: list[str], message: str = "工程文档校验失败") -> None:
        super().__init__(message)
        self.issues = issues

    def to_detail(self) -> dict:
        detail = super().to_detail()
        detail["issues"] = self.issues
        return detail


class EditingProjectBusyError(EditingError):
    code = "EDITING_PROJECT_BUSY"
    http_status = 503

    def __init__(self) -> None:
        super().__init__("项目正在被另一个写入占用，请稍后重试")


class EditingUndoUnavailableError(EditingError):
    code = "EDITING_UNDO_UNAVAILABLE"
    http_status = 409

    def __init__(self, message: str = "没有可撤销的操作") -> None:
        super().__init__(message)


class EditingRevisionConflictError(EditingError):
    code = "EDITING_REVISION_CONFLICT"
    http_status = 409

    def __init__(
        self,
        *,
        expected_revision: int,
        current_revision: int,
        sequence_id: str | None = None,
        target_id: str | None = None,
        changed: list[dict] | None = None,
    ) -> None:
        super().__init__("项目已被其他窗口修改，请刷新后重试")
        self.expected_revision = expected_revision
        self.current_revision = current_revision
        self.sequence_id = sequence_id
        self.target_id = target_id
        self.changed = changed or []

    def to_detail(self) -> dict:
        detail = super().to_detail()
        detail.update(
            {
                "expected_revision": self.expected_revision,
                "current_revision": self.current_revision,
                "changed": self.changed,
            }
        )
        if self.sequence_id is not None:
            detail["sequence_id"] = self.sequence_id
        if self.target_id is not None:
            detail["target_id"] = self.target_id
        return detail


class EditingDraftNotFoundError(EditingError):
    code = "EDITING_DRAFT_NOT_FOUND"
    http_status = 404

    def __init__(self, draft_id: str) -> None:
        super().__init__(f"草稿 {draft_id} 不存在或已过期")
        self.draft_id = draft_id

    def to_detail(self) -> dict:
        detail = super().to_detail()
        detail["draft_id"] = self.draft_id
        return detail


class EditingDraftBusyError(EditingError):
    code = "EDITING_DRAFT_BUSY"
    http_status = 409

    def __init__(self, project_id: str) -> None:
        super().__init__("该项目已有进行中的剪辑草稿，请先停止或提交")
        self.project_id = project_id


class EditingDraftConflictError(EditingError):
    code = "EDITING_DRAFT_CONFLICT"
    http_status = 409

    def __init__(
        self,
        *,
        draft_id: str,
        base_editing_revision: int,
        current_editing_revision: int,
        base_sequence_revision: int,
        current_sequence_revision: int,
        changed: list[dict] | None = None,
    ) -> None:
        super().__init__("正式工程在草稿期间被修改，请选择基于新版本重试或丢弃草稿")
        self.draft_id = draft_id
        self.base_editing_revision = base_editing_revision
        self.current_editing_revision = current_editing_revision
        self.base_sequence_revision = base_sequence_revision
        self.current_sequence_revision = current_sequence_revision
        self.changed = changed or []

    def to_detail(self) -> dict:
        detail = super().to_detail()
        detail.update(
            {
                "draft_id": self.draft_id,
                "base_editing_revision": self.base_editing_revision,
                "current_editing_revision": self.current_editing_revision,
                "base_sequence_revision": self.base_sequence_revision,
                "current_sequence_revision": self.current_sequence_revision,
                "changed": self.changed,
            }
        )
        return detail


_NOT_FOUND_CODES = {
    "asset": "EDITING_ASSET_NOT_FOUND",
    "item": "EDITING_ITEM_NOT_FOUND",
    "sequence": "EDITING_SEQUENCE_NOT_FOUND",
    "track": "EDITING_TRACK_NOT_FOUND",
    "storyboard": "EDITING_STORYBOARD_NOT_FOUND",
    "shot": "EDITING_SHOT_NOT_FOUND",
    "beat": "EDITING_BEAT_NOT_FOUND",
    "transcript": "EDITING_TRANSCRIPT_NOT_FOUND",
    "text_style": "EDITING_TEXT_STYLE_NOT_FOUND",
    "effect": "EDITING_EFFECT_NOT_FOUND",
    "transition": "EDITING_TRANSITION_NOT_FOUND",
    "linked_group": "EDITING_LINKED_GROUP_NOT_FOUND",
    "marker": "EDITING_MARKER_NOT_FOUND",
    "version": "EDITING_VERSION_NOT_FOUND",
    "checkpoint": "EDITING_CHECKPOINT_NOT_FOUND",
    "font": "EDITING_FONT_NOT_FOUND",
}
_NOT_FOUND_LABELS = {
    "asset": "素材",
    "item": "片段",
    "sequence": "序列",
    "track": "轨道",
    "storyboard": "故事板",
    "shot": "镜头",
    "beat": "beat",
    "transcript": "转录",
    "text_style": "文本样式",
    "effect": "效果",
    "transition": "转场",
    "linked_group": "联动组",
    "marker": "标记",
    "version": "版本",
    "checkpoint": "检查点",
    "font": "字体",
}


class EditingNotFoundError(EditingError):
    http_status = 404

    def __init__(self, kind: str, entity_id: str) -> None:
        self.kind = kind
        self.entity_id = entity_id
        self.code = _NOT_FOUND_CODES.get(kind, "EDITING_NOT_FOUND")
        label = _NOT_FOUND_LABELS.get(kind, "对象")
        super().__init__(f"{label} {entity_id} 不存在")

    def to_detail(self) -> dict:
        detail = super().to_detail()
        detail["entity_id"] = self.entity_id
        return detail


class EditingTimelineNotEmptyError(EditingError):
    """Raised when a replace-mode first cut would overwrite an edited timeline.

    ``state`` mirrors the ownership classification used by the editing agent:
    ``director_first_cut`` / ``user_built`` / ``mixed`` / ``unbound``.
    """

    code = "EDITING_TIMELINE_NOT_EMPTY"
    http_status = 409

    def __init__(
        self,
        message: str,
        *,
        state: str = "unknown",
        item_count: int = 0,
        user_item_count: int = 0,
    ) -> None:
        super().__init__(message)
        self.state = state
        self.item_count = item_count
        self.user_item_count = user_item_count

    def to_detail(self) -> dict:
        detail = super().to_detail()
        detail.update(
            {
                "state": self.state,
                "item_count": self.item_count,
                "user_item_count": self.user_item_count,
            }
        )
        return detail


class EditingItemOverlapError(EditingError):
    code = "EDITING_ITEM_OVERLAP"
    http_status = 422

    def __init__(
        self,
        message: str = "片段会与同轨已有片段重叠",
        *,
        path: str | None = None,
        current_revision: int | None = None,
        track_id: str | None = None,
        candidate_item_id: str | None = None,
        conflict_item_id: str | None = None,
        conflict_start_ms: int | None = None,
        conflict_end_ms: int | None = None,
        candidate_start_ms: int | None = None,
        candidate_end_ms: int | None = None,
    ) -> None:
        super().__init__(message)
        self.path = path
        self.current_revision = current_revision
        self.track_id = track_id
        self.candidate_item_id = candidate_item_id
        self.conflict_item_id = conflict_item_id
        self.conflict_start_ms = conflict_start_ms
        self.conflict_end_ms = conflict_end_ms
        self.candidate_start_ms = candidate_start_ms
        self.candidate_end_ms = candidate_end_ms

    def to_detail(self) -> dict:
        detail = super().to_detail()
        if self.path is not None:
            detail["path"] = self.path
        if self.current_revision is not None:
            detail["current_revision"] = self.current_revision
        for key, value in (
            ("track_id", self.track_id),
            ("candidate_item_id", self.candidate_item_id),
            ("conflict_item_id", self.conflict_item_id),
            ("conflict_start_ms", self.conflict_start_ms),
            ("conflict_end_ms", self.conflict_end_ms),
            ("candidate_start_ms", self.candidate_start_ms),
            ("candidate_end_ms", self.candidate_end_ms),
        ):
            if value is not None:
                detail[key] = value
        return detail


class EditingSourceRangeError(EditingError):
    code = "EDITING_SOURCE_RANGE_EXCEEDED"
    http_status = 422

    def __init__(
        self,
        message: str = "片段使用了素材范围之外的内容",
        *,
        path: str | None = None,
        current_revision: int | None = None,
        asset_id: str | None = None,
        asset_duration_ms: int | None = None,
        source_in_ms: int | None = None,
        source_out_ms: int | None = None,
    ) -> None:
        super().__init__(message)
        self.path = path
        self.current_revision = current_revision
        self.asset_id = asset_id
        self.asset_duration_ms = asset_duration_ms
        self.source_in_ms = source_in_ms
        self.source_out_ms = source_out_ms

    def to_detail(self) -> dict:
        detail = super().to_detail()
        if self.path is not None:
            detail["path"] = self.path
        if self.current_revision is not None:
            detail["current_revision"] = self.current_revision
        for key, value in (
            ("asset_id", self.asset_id),
            ("asset_duration_ms", self.asset_duration_ms),
            ("source_in_ms", self.source_in_ms),
            ("source_out_ms", self.source_out_ms),
        ):
            if value is not None:
                detail[key] = value
        return detail


class EditingTimeRangeError(EditingError):
    code = "EDITING_INVALID_TIME_RANGE"
    http_status = 422

    def __init__(self, message: str = "时间范围不合法") -> None:
        super().__init__(message)


class EditingSequenceLockedError(EditingError):
    code = "EDITING_SEQUENCE_LOCKED"
    http_status = 409

    def __init__(self, target: str = "序列") -> None:
        super().__init__(f"{target}已锁定，暂时不能修改")


# --- P1 editing errors ----------------------------------------------------


class EditingSchemaMigrationFailedError(EditingError):
    code = "EDITING_SCHEMA_MIGRATION_FAILED"
    http_status = 500

    def __init__(self, detail: str = "") -> None:
        message = "工程文件从 1.0 迁移到 1.1 失败"
        if detail:
            message = f"{message}：{detail}"
        super().__init__(message)


class EditingAnalysisNotReadyError(EditingError):
    code = "EDITING_ANALYSIS_NOT_READY"
    http_status = 409

    def __init__(self, message: str = "素材还没有可用的分析结果") -> None:
        super().__init__(message)


class EditingTranscriptExistsError(EditingError):
    code = "EDITING_TRANSCRIPT_EXISTS"
    http_status = 409

    def __init__(self, transcript_id: str) -> None:
        super().__init__(f"素材已经有转录 {transcript_id}，需要 force=true 才能覆盖")
        self.transcript_id = transcript_id

    def to_detail(self) -> dict:
        detail = super().to_detail()
        detail["transcript_id"] = self.transcript_id
        return detail


class EditingStoryboardNotApprovedError(EditingError):
    code = "EDITING_STORYBOARD_NOT_APPROVED"
    http_status = 409

    def __init__(self) -> None:
        super().__init__("故事板还没批准，不能绑定时间线")


class EditingEffectUnsupportedError(EditingError):
    code = "EDITING_EFFECT_UNSUPPORTED"
    http_status = 422

    def __init__(self, effect_type: str) -> None:
        super().__init__(f"不支持的效果类型：{effect_type}")
        self.effect_type = effect_type


class EditingKeyframesNotSupportedError(EditingError):
    code = "EDITING_KEYFRAMES_NOT_SUPPORTED"
    http_status = 422

    def __init__(self) -> None:
        super().__init__("P1 只支持静态效果参数，不支持关键帧")


class EditingTransitionInvalidCutError(EditingError):
    code = "EDITING_TRANSITION_INVALID_CUT"
    http_status = 422

    def __init__(self, message: str = "转场两端必须同轨且首尾相接") -> None:
        super().__init__(message)


class EditingInsufficientHandleError(EditingError):
    code = "EDITING_INSUFFICIENT_HANDLE"
    http_status = 422

    def __init__(
        self,
        message: str = "转场需要的素材余量不足",
        *,
        path: str | None = None,
        current_revision: int | None = None,
    ) -> None:
        super().__init__(message)
        self.path = path
        self.current_revision = current_revision

    def to_detail(self) -> dict:
        detail = super().to_detail()
        if self.path is not None:
            detail["path"] = self.path
        if self.current_revision is not None:
            detail["current_revision"] = self.current_revision
        return detail


class EditingLinkedGroupInvalidError(EditingError):
    code = "EDITING_LINKED_GROUP_INVALID"
    http_status = 422

    def __init__(self, message: str = "联动组内容不合法") -> None:
        super().__init__(message)


class EditingTrackLockedError(EditingError):
    code = "EDITING_TRACK_LOCKED"
    http_status = 409

    def __init__(self) -> None:
        super().__init__("轨道已锁定，暂时不能修改")


class EditingSnapshotCorruptError(EditingError):
    code = "EDITING_SNAPSHOT_CORRUPT"
    http_status = 500

    def __init__(self, message: str = "快照或索引损坏") -> None:
        super().__init__(message)


class EditingWorkspaceInvalidError(EditingError):
    code = "EDITING_WORKSPACE_INVALID"
    http_status = 422

    def __init__(self, message: str = "workspace 结构非法") -> None:
        super().__init__(message)


class EditingChangeFeedGapError(EditingError):
    code = "EDITING_CHANGE_FEED_GAP"
    http_status = 409

    def __init__(self, message: str = "变更流已经断档，请重新加载") -> None:
        super().__init__(message)


class EditingSubtitleExportFailedError(EditingError):
    code = "EDITING_SUBTITLE_EXPORT_FAILED"
    http_status = 500

    def __init__(self, message: str = "SRT 导出失败") -> None:
        super().__init__(message)
