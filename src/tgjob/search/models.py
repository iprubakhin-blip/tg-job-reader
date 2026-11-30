from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from tgjob.common.channel_ref import normalize_channel_ref
from tgjob.common.constants import (
    MAX_CHANNEL_FILTERS,
    MAX_KEYWORDS,
    MAX_PHRASES,
    MAX_QUERY_LENGTH,
)
from tgjob.common.errors import AppError


class SearchQuery(BaseModel):
    query: str | None = Field(default=None, max_length=MAX_QUERY_LENGTH)
    keywords_any: list[str] = Field(default_factory=list, max_length=MAX_KEYWORDS)
    keywords_all: list[str] = Field(default_factory=list, max_length=MAX_KEYWORDS)
    phrases: list[str] = Field(default_factory=list, max_length=MAX_PHRASES)
    channels: list[str] = Field(default_factory=list, max_length=MAX_CHANNEL_FILTERS)
    categories: list[str] = Field(default_factory=list, max_length=MAX_CHANNEL_FILTERS)
    regions: list[str] = Field(default_factory=list, max_length=MAX_CHANNEL_FILTERS)
    since: datetime | None = None
    until: datetime | None = None
    limit: int = Field(default=50, ge=1, le=200)
    cursor: str | None = Field(default=None, max_length=4096)
    sort: Literal["newest", "oldest", "relevance"] = "newest"

    @field_validator("query")
    @classmethod
    def nonempty_query(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("query must not be blank")
        return value

    @field_validator("keywords_any", "keywords_all", "phrases")
    @classmethod
    def bounded_terms(cls, values: list[str]) -> list[str]:
        result = []
        for value in values:
            value = value.strip()
            if not value or len(value) > 256:
                raise ValueError("Search terms must contain 1-256 characters")
            result.append(value)
        return result

    @field_validator("channels")
    @classmethod
    def normalized_channels(cls, values: list[str]) -> list[str]:
        try:
            return [normalize_channel_ref(value) for value in values]
        except AppError as exc:
            raise ValueError(exc.message) from exc

    @field_validator("categories", "regions")
    @classmethod
    def bounded_tags(cls, values: list[str]) -> list[str]:
        result = []
        for value in values:
            value = value.strip().casefold()
            if not value or len(value) > 64:
                raise ValueError("Filter tags must contain 1-64 characters")
            result.append(value)
        return result

    @field_validator("since", "until")
    @classmethod
    def aware_dates(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("Timezone-aware UTC timestamps are required")
        return value

    @model_validator(mode="after")
    def valid_range(self) -> "SearchQuery":
        if self.since and self.until and self.since >= self.until:
            raise ValueError("since must be before until")
        if self.sort == "relevance" and not (
            self.query or self.keywords_any or self.keywords_all or self.phrases
        ):
            raise ValueError("relevance sorting requires a text query")
        return self


class BatchSearch(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    search: SearchQuery
