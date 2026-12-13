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