from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.project import ProjectOrientation, ProjectStatus
from app.schemas.media import MediaFileRead


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    orientation: Literal["landscape", "portrait", "square"]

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
    created_at: datetime
    updated_at: datetime
    media_files: list[MediaFileRead] = Field(default_factory=list)