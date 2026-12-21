"""Synchronous serve-time decision engine.

The hot path is pure CPU and in-memory lookups: campaign rules, cached
frequency and scores, then explicit reason codes. Model fallback is a
separate async step and is skipped unless the caller opts in.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from app.cache.context import ContextCache
from app.decision.gemini import GeminiAdvisor
from app.decision.rules import CampaignRule, RuleSet
from app.models.schemas import DecisionRequest


@dataclass(frozen=True)
class DecisionOutcome:
    decision: str
    serve: bool
    variant_id: str | None
    bid_adjustment: float | None
    adjusted_bid_cpm: float | None
    reason_codes: tuple[str, ...]
    model_used: bool
    rule_version: str
    edge_case: bool


class DecisionEngine:
    def __init__(
        self,
        rules: RuleSet,
        context: ContextCache,
        advisor: GeminiAdvisor | None = None,
        gemini_mode: str = "off",
    ) -> None:
        self._rules = rules
        self._context = context
        self._advisor = advisor
        self._gemini_mode = gemini_mode

    @property
    def rule_version(self) -> str:
        return self._rules.version

    @property
    def campaign_ids(self) -> list[str]:
        return sorted(self._rules.campaigns)

    def decide(self, request: DecisionRequest) -> DecisionOutcome:
        """Deterministic hot path. Never performs network I/O."""
        campaign = self._rules.get(request.campaign_id)
        if campaign is None:
            return self._suppress("CAMPAIGN_NOT_FOUND")
        if not campaign.active:
            return self._suppress("CAMPAIGN_INACTIVE")
        if not campaign.budget_remaining:
            return self._suppress("BUDGET_EXHAUSTED")

        flags = self._brand_flags(request)
        blocked = {flag.lower() for flag in campaign.blocked_brand_safety}
        if blocked.intersection(flags):
            return self._suppress("BRAND_SAFETY")

        if campaign.allowed_geos and request.user.geo:
            allowed = {geo.upper() for geo in campaign.allowed_geos}
            if request.user.geo.upper() not in allowed:
                return self._suppress("TARGETING_GEO")

        if campaign.allowed_devices and request.user.device:
            allowed_devices = {device.lower() for device in campaign.allowed_devices}
            if request.user.device.lower() not in allowed_devices:
                return self._suppress("TARGETING_DEVICE")

        frequency = self._frequency(request)
        if campaign.frequency_cap is not None and frequency >= campaign.frequency_cap:
            return self._suppress("FREQUENCY_CAP")

        if request.bid_cpm < request.floor_cpm:
            return self._suppress("BELOW_FLOOR")

        viewability = self._viewability(request)
        if (
            campaign.min_viewability is not None
            and viewability is not None
            and viewability < campaign.min_viewability
        ):
            return self._suppress("VIEWABILITY")

        quality = self._quality(request)
        reasons: list[str] = []
        edge_case = False
        if quality is None:
            quality = 0.5
            reasons.append("SCORE_DEFAULTED")
        else:
            low = campaign.quality_threshold - campaign.edge_band_width
            high = campaign.quality_threshold + campaign.edge_band_width
            if low <= quality <= high:
                edge_case = True
                reasons.append("EDGE_BAND")

        if quality < campaign.quality_threshold:
            return self._suppress("QUALITY_THRESHOLD", extra=tuple(reasons), edge_case=edge_case)

        variant_id = self._choose_variant(campaign, request)
        if variant_id != campaign.default_variant:
            reasons.append("VARIANT_SELECTED")

        multiplier = 1.0
        adjusted = request.bid_cpm
        if campaign.bid_adjustment is not None:
            adjustment = campaign.bid_adjustment
            if quality >= adjustment.boost_if_quality_gte:
                multiplier = adjustment.boost_multiplier
            elif quality < adjustment.shade_if_quality_lt:
                multiplier = adjustment.shade_multiplier
            adjusted = round(request.bid_cpm * multiplier, 4)
            if multiplier != 1.0:
                reasons.append("BID_ADJUSTED")
            if adjusted < request.floor_cpm:
                return self._suppress(
                    "BID_SHADED_BELOW_FLOOR",
                    extra=tuple(reasons),
                    edge_case=edge_case,
                )

        reasons.append("SERVE_OK")

        if campaign.mode == "log_only":
            return DecisionOutcome(
                decision="log_only",
                serve=False,
                variant_id=variant_id,
                bid_adjustment=multiplier,
                adjusted_bid_cpm=adjusted,
                reason_codes=("LOG_ONLY", *reasons),
                model_used=False,
                rule_version=self._rules.version,
                edge_case=edge_case,
            )

        if variant_id != campaign.default_variant:
            action = "variant"
        elif multiplier != 1.0:
            action = "bid_adjust"
        else:
            action = "serve"

        return DecisionOutcome(
            decision=action,
            serve=True,
            variant_id=variant_id,
            bid_adjustment=multiplier,
            adjusted_bid_cpm=adjusted,
            reason_codes=tuple(reasons),
            model_used=False,
            rule_version=self._rules.version,
            edge_case=edge_case,
        )

    async def decide_with_fallback(self, request: DecisionRequest) -> DecisionOutcome:
        outcome = self.decide(request)
        if not self._fallback_allowed(request, outcome):
            return outcome
        assert self._advisor is not None
        try:
            advice = await self._advisor.advise(request)
        except Exception:
            return DecisionOutcome(
                decision=outcome.decision,
                serve=outcome.serve,
                variant_id=outcome.variant_id,
                bid_adjustment=outcome.bid_adjustment,
                adjusted_bid_cpm=outcome.adjusted_bid_cpm,
                reason_codes=(*outcome.reason_codes, "MODEL_UNAVAILABLE"),
                model_used=False,
                rule_version=outcome.rule_version,
                edge_case=True,
            )
        if advice == "suppress":
            return DecisionOutcome(
                decision="suppress",
                serve=False,
                variant_id=None,
                bid_adjustment=None,
                adjusted_bid_cpm=None,
                reason_codes=("MODEL_SUPPRESS", "EDGE_BAND"),
                model_used=True,
                rule_version=outcome.rule_version,
                edge_case=True,
            )
        return DecisionOutcome(
            decision=outcome.decision,
            serve=outcome.serve,
            variant_id=outcome.variant_id,
            bid_adjustment=outcome.bid_adjustment,
            adjusted_bid_cpm=outcome.adjusted_bid_cpm,
            reason_codes=(*outcome.reason_codes, "MODEL_SERVE"),
            model_used=True,
            rule_version=outcome.rule_version,
            edge_case=True,
        )

    def _fallback_allowed(self, request: DecisionRequest, outcome: DecisionOutcome) -> bool:
        if self._gemini_mode == "off" or self._advisor is None:
            return False
        if not request.allow_model_fallback:
            return False
        if not outcome.edge_case or not outcome.serve:
            return False
        return True

    def _suppress(
        self,
        reason: str,
        extra: tuple[str, ...] = (),
        edge_case: bool = False,
    ) -> DecisionOutcome:
        codes = (reason, *extra) if extra else (reason,)
        return DecisionOutcome(
            decision="suppress",
            serve=False,
            variant_id=None,
            bid_adjustment=None,
            adjusted_bid_cpm=None,
            reason_codes=codes,
            model_used=False,
            rule_version=self._rules.version,
            edge_case=edge_case,
        )

    def _brand_flags(self, request: DecisionRequest) -> set[str]:
        flags = {flag.lower() for flag in request.inventory.brand_safety_flags}
        cached = self._context.inventory(request.inventory.slot_id)
        if cached is not None:
            flags.update(flag.lower() for flag in cached.brand_safety_flags)
        return flags

    def _frequency(self, request: DecisionRequest) -> int:
        if request.user.frequency_count is not None:
            return request.user.frequency_count
        cached = self._context.frequency(request.user.match_key, request.campaign_id)
        return 0 if cached is None else cached

    def _viewability(self, request: DecisionRequest) -> float | None:
        if request.inventory.viewability is not None:
            return request.inventory.viewability
        cached = self._context.inventory(request.inventory.slot_id)
        if cached is None:
            return None
        return cached.viewability

    def _quality(self, request: DecisionRequest) -> float | None:
        if request.scores.quality is not None:
            return request.scores.quality
        return self._context.quality(request.user.match_key, request.campaign_id)

    def _choose_variant(self, campaign: CampaignRule, request: DecisionRequest) -> str:
        relevance = request.scores.relevance
        if relevance is None:
            return campaign.default_variant
        eligible = [
            variant
            for variant in campaign.variants
            if relevance >= variant.min_relevance and variant.weight > 0
        ]
        if not eligible:
            return campaign.default_variant
        total = sum(variant.weight for variant in eligible)
        digest = hashlib.sha256(
            f"{request.user.match_key}:{campaign.campaign_id}".encode("utf-8")
        ).hexdigest()
        bucket = int(digest, 16) % total
        cursor = 0
        for variant in eligible:
            cursor += variant.weight
            if bucket < cursor:
                return variant.id
        return eligible[-1].id
