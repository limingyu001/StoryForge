from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.project import ProjectOrientation, ProjectStatus
from app.schemas.media import MediaFileRead


ProjectAgentMode = Literal["storyboard", "shot_list"]


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    orientation: Literal["landscape", "portrait", "square"]
    # Optional, explicit authoring mode. ``None`` keeps the default behavior:
    # the director decides between storyboard and shotsList each turn.
    agent_mode: ProjectAgentMode | None = None

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("项目名称不能为空")
        return value


class ProjectAnalysisBrief(BaseModel):
    """一份足以在墙面上做备注的轻量分析摘要。

    只从项目当前激活的分析文档里取标题、关键词、类型和统计数字，
    让首页的项目列表不用再为每张便签单独请求完整的分析结果。
    """

    title: str = ""
    one_line_summary: str = ""
    content_type: str = ""
    keywords: list[str] = Field(default_factory=list)
    tone: list[str] = Field(default_factory=list)
    scene_count: int = 0
    key_moment_count: int = 0
    audio_event_count: int = 0
    analyzed_media_count: int = 0


class ProjectRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    status: ProjectStatus
    orientation: ProjectOrientation
    agent_mode: ProjectAgentMode | None = None
    created_at: datetime
    updated_at: datetime
    media_files: list[MediaFileRead] = Field(default_factory=list)
    analysis: ProjectAnalysisBrief | None = None
