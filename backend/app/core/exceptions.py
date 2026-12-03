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


class EditingRevisionConflictError(EditingError):
    code = "EDITING_REVISION_CONFLICT"
    http_status = 409

    def __init__(
        self, *, expected_revision: int, current_revision: int, sequence_id: str
    ) -> None:
        super().__init__("项目已被其他窗口修改，请刷新后重试")
        self.expected_revision = expected_revision
        self.current_revision = current_revision
        self.sequence_id = sequence_id

    def to_detail(self) -> dict:
        detail = super().to_detail()
        detail.update(
            {
                "expected_revision": self.expected_revision,
                "current_revision": self.current_revision,
                "sequence_id": self.sequence_id,
            }
        )
        return detail


_NOT_FOUND_CODES = {
    "asset": "EDITING_ASSET_NOT_FOUND",
    "item": "EDITING_ITEM_NOT_FOUND",
    "sequence": "EDITING_SEQUENCE_NOT_FOUND",
    "track": "EDITING_TRACK_NOT_FOUND",
}
_NOT_FOUND_LABELS = {
    "asset": "素材",
    "item": "片段",
    "sequence": "序列",
    "track": "轨道",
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


class EditingItemOverlapError(EditingError):
    code = "EDITING_ITEM_OVERLAP"
    http_status = 422

    def __init__(
        self,
        message: str = "片段会与同轨已有片段重叠",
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


class EditingSourceRangeError(EditingError):
    code = "EDITING_SOURCE_RANGE_EXCEEDED"
    http_status = 422

    def __init__(
        self,
        message: str = "片段使用了素材范围之外的内容",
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