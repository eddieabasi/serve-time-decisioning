"""Campaign rule models and startup loader.

Rules are parsed once and treated as immutable on the request path.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class VariantRule(BaseModel):
    id: str
    weight: int = Field(ge=0)
    min_relevance: float = Field(ge=0.0, le=1.0)


class BidAdjustmentRule(BaseModel):
    boost_if_quality_gte: float = Field(ge=0.0, le=1.0)
    boost_multiplier: float = Field(gt=0.0)
    shade_if_quality_lt: float = Field(ge=0.0, le=1.0)
    shade_multiplier: float = Field(gt=0.0)


class CampaignRule(BaseModel):
    campaign_id: str
    active: bool = True
    mode: Literal["serve", "log_only"] = "serve"
    advertiser_id: str
    blocked_brand_safety: list[str] = Field(default_factory=list)
    allowed_geos: list[str] = Field(default_factory=list)
    allowed_devices: list[str] = Field(default_factory=list)
    frequency_cap: int | None = Field(default=None, ge=0)
    quality_threshold: float = Field(default=0.45, ge=0.0, le=1.0)
    edge_band_width: float = Field(default=0.04, ge=0.0, le=0.5)
    min_viewability: float | None = Field(default=None, ge=0.0, le=1.0)
    budget_remaining: bool = True
    default_variant: str
    variants: list[VariantRule]
    bid_adjustment: BidAdjustmentRule | None = None

    @model_validator(mode="after")
    def default_variant_exists(self) -> CampaignRule:
        ids = {variant.id for variant in self.variants}
        if self.default_variant not in ids:
            raise ValueError(f"default_variant {self.default_variant} is not in variants")
        if not self.variants:
            raise ValueError("campaign must declare at least one variant")
        return self


class RuleSet(BaseModel):
    version: str
    campaigns: dict[str, CampaignRule]

    def get(self, campaign_id: str) -> CampaignRule | None:
        return self.campaigns.get(campaign_id)


def load_rules(path: Path) -> RuleSet:
    raw = json.loads(path.read_text(encoding="utf-8"))
    campaigns: dict[str, CampaignRule] = {}
    for campaign_id, payload in raw["campaigns"].items():
        campaigns[campaign_id] = CampaignRule(campaign_id=campaign_id, **payload)
    return RuleSet(version=raw["version"], campaigns=campaigns)
