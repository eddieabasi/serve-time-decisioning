"""HTTP routes for health, rule inspection, and serve-time decisions."""

from __future__ import annotations

import time
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Request

from app.models.schemas import (
    DecisionRequest,
    DecisionResponse,
    HealthResponse,
    RulesResponse,
)

router = APIRouter()


def _state(request: Request):
    return request.app.state


@router.get("/health", response_model=HealthResponse)
async def health(request: Request) -> HealthResponse:
    state = _state(request)
    return HealthResponse(
        status="ok",
        rules_version=state.engine.rule_version,
        campaigns_loaded=len(state.engine.campaign_ids),
        gemini_mode=state.settings.gemini_mode,
        pubsub_enabled=state.settings.pubsub_enabled,
        latency_budget_ms=state.settings.latency_budget_ms,
    )


@router.get("/rules", response_model=RulesResponse)
async def rules(
    request: Request,
    x_admin_token: Annotated[str | None, Header()] = None,
) -> RulesResponse:
    state = _state(request)
    expected = state.settings.admin_token
    if expected and x_admin_token != expected:
        raise HTTPException(status_code=401, detail="admin token required")
    campaign_ids = state.engine.campaign_ids
    return RulesResponse(
        version=state.engine.rule_version,
        campaign_ids=campaign_ids,
        campaigns_loaded=len(campaign_ids),
    )


@router.post("/decide", response_model=DecisionResponse)
async def decide(payload: DecisionRequest, request: Request) -> DecisionResponse:
    state = _state(request)
    started = time.perf_counter()
    if payload.allow_model_fallback and state.settings.gemini_mode != "off":
        outcome = await state.engine.decide_with_fallback(payload)
    else:
        outcome = state.engine.decide(payload)
    latency_ms = (time.perf_counter() - started) * 1000.0
    state.emitter.emit_nowait(
        {
            "request_id": payload.request_id,
            "campaign_id": payload.campaign_id,
            "slot_id": payload.inventory.slot_id,
            "decision": outcome.decision,
            "serve": outcome.serve,
            "reason_codes": list(outcome.reason_codes),
            "variant_id": outcome.variant_id,
            "latency_ms": round(latency_ms, 3),
            "model_used": outcome.model_used,
            "rule_version": outcome.rule_version,
        }
    )
    return DecisionResponse(
        request_id=payload.request_id,
        decision=outcome.decision,  # type: ignore[arg-type]
        serve=outcome.serve,
        variant_id=outcome.variant_id,
        bid_adjustment=outcome.bid_adjustment,
        adjusted_bid_cpm=outcome.adjusted_bid_cpm,
        reason_codes=list(outcome.reason_codes),
        latency_ms=round(latency_ms, 3),
        model_used=outcome.model_used,
        rule_version=outcome.rule_version,
    )
