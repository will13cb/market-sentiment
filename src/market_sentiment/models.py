from datetime import date, datetime
from typing import Annotated
from zoneinfo import ZoneInfo

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

Nonempty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Document(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: Nonempty
    text: Nonempty
    source: Nonempty
    published_at: datetime
    observed_at: datetime
    symbols: list[Nonempty] = Field(min_length=1)
    event_ids: list[Nonempty] = Field(default_factory=list)
    url: str | None = None

    @field_validator("published_at", "observed_at")
    @classmethod
    def aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("timestamps must include a timezone")
        return value

    @field_validator("symbols")
    @classmethod
    def unique_symbols(cls, values: list[str]) -> list[str]:
        return sorted({value.upper() for value in values})

    @property
    def available_at(self) -> datetime:
        return max(self.published_at, self.observed_at)


class Sentiment(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    score: float = Field(ge=-1, le=1)


class ScoredDocument(BaseModel):
    document: Document
    symbol: str
    score: float = Field(ge=-1, le=1)
    scorer: str


class FeatureRow(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    schema_version: str = "1"
    symbol: str
    trading_date: str
    as_of: datetime
    window_hours: int
    scorer: str
    sentiment_mean: float | None = Field(ge=-1, le=1)
    sentiment_std: float | None = Field(ge=0, le=1)
    sentiment_positive_share: float | None = Field(ge=0, le=1)
    sentiment_negative_share: float | None = Field(ge=0, le=1)
    sentiment_document_count: int = Field(ge=0)

    @model_validator(mode="after")
    def valid_snapshot(self):
        if self.schema_version != "1" or self.window_hours <= 0:
            raise ValueError("unsupported schema version or invalid window")
        if self.as_of.tzinfo is None or self.as_of.utcoffset() is None:
            raise ValueError("as_of must include a timezone")
        if (
            date.fromisoformat(self.trading_date)
            != self.as_of.astimezone(ZoneInfo("America/New_York")).date()
        ):
            raise ValueError("trading_date must match as_of in America/New_York")
        values = [
            self.sentiment_mean,
            self.sentiment_std,
            self.sentiment_positive_share,
            self.sentiment_negative_share,
        ]
        if self.sentiment_document_count == 0 and any(v is not None for v in values):
            raise ValueError("no coverage requires null sentiment statistics")
        if self.sentiment_document_count > 0 and any(v is None for v in values):
            raise ValueError("covered snapshots require sentiment statistics")
        return self
