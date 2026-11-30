from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator

from tgjob.search.models import SearchQuery


class BatchSearchItem(SearchQuery):
    id: str = Field(min_length=1, max_length=64)


class BatchSearchRequest(BaseModel):
    searches: list[BatchSearchItem] = Field(min_length=1, max_length=20)


class PreviewRequest(BaseModel):
    since: datetime
    until: datetime | None = None
    limit: int = Field(default=200, ge=1, le=200)

    @field_validator("since", "until")
    @classmethod
    def aware_dates(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("Timezone-aware UTC timestamps are required")
        return value.astimezone(UTC) if value else value

    @model_validator(mode="after")
    def valid_range(self) -> "PreviewRequest":
        if self.until and self.since >= self.until:
            raise ValueError("since must be before until")
        return self


class ErrorEnvelope(BaseModel):
    error: dict[str, Any]
