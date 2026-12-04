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


class DirectorJobNotFoundError(StoryForgeError):
    def __init__(self, job_id: str) -> None:
        super().__init__(f"导演作业 {job_id} 不存在")
        self.job_id = job_id


class DirectorJobConflictError(StoryForgeError):
    """Raised when an action is not legal for the job's current state."""