"""Minimal request and response models for serve-time decisions."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

DecisionAction = Literal["serve", "suppress", "variant", "bid_adjust", "log_only"]


class UserSignals(BaseModel):
    """Privacy-minimized user signals. match_key is a hashed identifier."""

    match_key: str = Field(min_length=4, max_length=128)
    segments: list[str] = Field(default_factory=list)
    frequency_count: int | None = Field(default=None, ge=0)
    geo: str | None = Field(default=None, max_length=8)
    device: str | None = Field(default=None, max_length=32)


class InventoryAttributes(BaseModel):
    slot_id: str = Field(min_length=1, max_length=128)
    publisher_id: str = Field(min_length=1, max_length=128)
    placement: str = Field(min_length=1, max_length=64)
    categories: list[str] = Field(default_factory=list)
    brand_safety_flags: list[str] = Field(default_factory=list)
    viewability: float | None = Field(default=None, ge=0.0, le=1.0)


class PrecomputedScores(BaseModel):
    quality: float | None = Field(default=None, ge=0.0, le=1.0)
    predicted_ctr: float | None = Field(default=None, ge=0.0, le=1.0)
    relevance: float | None = Field(default=None, ge=0.0, le=1.0)


class DecisionRequest(BaseModel):
    """Impression-time decision request. Payload stays small on purpose."""

    request_id: str = Field(min_length=1, max_length=128)
    user: UserSignals
    inventory: InventoryAttributes
    campaign_id: str = Field(min_length=1, max_length=128)
    bid_cpm: float = Field(ge=0.0)
    floor_cpm: float = Field(ge=0.0)
    scores: PrecomputedScores = Field(default_factory=PrecomputedScores)
    allow_model_fallback: bool = False

    @field_validator("campaign_id", "request_id")
    @classmethod
    def strip_ids(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("must not be blank")
        return stripped


class DecisionResponse(BaseModel):
    request_id: str
    decision: DecisionAction
    serve: bool
    variant_id: str | None = None
    bid_adjustment: float | None = None
    adjusted_bid_cpm: float | None = None
    reason_codes: list[str]
    latency_ms: float
    model_used: bool = False
    rule_version: str


class HealthResponse(BaseModel):
    status: Literal["ok"]
    rules_version: str
    campaigns_loaded: int
    gemini_mode: str
    pubsub_enabled: bool
    latency_budget_ms: int


class RulesResponse(BaseModel):
    version: str
    campaign_ids: list[str]
    campaigns_loaded: int
