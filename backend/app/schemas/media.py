from datetime import datetime

from pydantic import BaseModel, ConfigDict


class MediaFileRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    file_name: str
    file_type: str
    file_size: int
    created_at: datetime