from typing import Literal

from pydantic import BaseModel, Field, field_validator

from tgjob.common.channel_ref import normalize_channel_ref

SourceType = Literal[
    "job_feed", "recruiter", "community", "founder", "company", "aggregator", "other"
]
TrustLabel = Literal["curated", "known", "discovered", "noisy", "unknown"]


class ChannelInput(BaseModel):
    username: str
    enabled: bool = True
    categories: list[str] = Field(default_factory=list, max_length=50)
    regions: list[str] = Field(default_factory=list, max_length=50)
    source_type: SourceType = "other"
    trust_label: TrustLabel = "unknown"
    notes: str = Field(default="", max_length=2000)

    @field_validator("username")
    @classmethod
    def valid_username(cls, value: str) -> str:
        return normalize_channel_ref(value)

    @field_validator("categories", "regions")
    @classmethod
    def normalized_tags(cls, values: list[str]) -> list[str]:
        result: list[str] = []
        for value in values:
            tag = value.strip().casefold()
            if not tag or len(tag) > 64:
                raise ValueError("Tags must contain 1-64 characters")
            if tag not in result:
                result.append(tag)
        return result


class RegistrySeed(BaseModel):
    version: Literal[1]
    channels: list[ChannelInput]
