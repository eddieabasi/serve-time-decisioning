from app.decision.engine import DecisionEngine
from app.models.schemas import DecisionRequest
from tests.conftest import load_fixture


def _request(**overrides) -> DecisionRequest:
    payload = load_fixture("decide_eligible.json")
    payload.update(overrides)
    return DecisionRequest.model_validate(payload)


def test_eligible_request_serves_with_reason_codes(engine: DecisionEngine, eligible_request: DecisionRequest) -> None:
    outcome = engine.decide(eligible_request)
    assert outcome.serve is True
    assert outcome.decision in {"serve", "variant", "bid_adjust"}
    assert "SERVE_OK" in outcome.reason_codes
    assert "BID_ADJUSTED" in outcome.reason_codes
    assert outcome.adjusted_bid_cpm == 2.64
    assert outcome.variant_id in {"v_control", "v_offer"}
    assert outcome.model_used is False


def test_brand_safety_uses_cached_inventory_flags(engine: DecisionEngine) -> None:
    request = DecisionRequest.model_validate(load_fixture("decide_brand_safety.json"))
    outcome = engine.decide(request)
    assert outcome.decision == "suppress"
    assert outcome.serve is False
    assert outcome.reason_codes[0] == "BRAND_SAFETY"


def test_bid_below_floor_is_suppressed(engine: DecisionEngine) -> None:
    request = DecisionRequest.model_validate(load_fixture("decide_below_floor.json"))
    outcome = engine.decide(request)
    assert outcome.reason_codes == ("BELOW_FLOOR",)


def test_frequency_cap_from_cache(engine: DecisionEngine) -> None:
    request = _request()
    payload = request.model_dump()
    payload["user"]["match_key"] = "mk_capped"
    payload["user"]["frequency_count"] = None
    outcome = engine.decide(DecisionRequest.model_validate(payload))
    assert outcome.reason_codes == ("FREQUENCY_CAP",)


def test_request_frequency_overrides_cache(engine: DecisionEngine) -> None:
    payload = load_fixture("decide_eligible.json")
    payload["user"]["match_key"] = "mk_capped"
    payload["user"]["frequency_count"] = 1
    outcome = engine.decide(DecisionRequest.model_validate(payload))
    assert outcome.serve is True


def test_geo_and_device_targeting(engine: DecisionEngine) -> None:
    geo_payload = load_fixture("decide_eligible.json")
    geo_payload["user"]["geo"] = "KE"
    assert engine.decide(DecisionRequest.model_validate(geo_payload)).reason_codes == ("TARGETING_GEO",)

    device_payload = load_fixture("decide_eligible.json")
    device_payload["user"]["device"] = "tablet"
    assert engine.decide(DecisionRequest.model_validate(device_payload)).reason_codes == (
        "TARGETING_DEVICE",
    )


def test_quality_threshold_and_missing_campaign(engine: DecisionEngine) -> None:
    low = load_fixture("decide_eligible.json")
    low["scores"]["quality"] = 0.2
    outcome = engine.decide(DecisionRequest.model_validate(low))
    assert outcome.reason_codes[0] == "QUALITY_THRESHOLD"

    missing = load_fixture("decide_eligible.json")
    missing["campaign_id"] = "camp_unknown"
    assert engine.decide(DecisionRequest.model_validate(missing)).reason_codes == ("CAMPAIGN_NOT_FOUND",)


def test_paused_and_exhausted_campaigns(engine: DecisionEngine) -> None:
    paused = load_fixture("decide_eligible.json")
    paused["campaign_id"] = "camp_paused"
    assert engine.decide(DecisionRequest.model_validate(paused)).reason_codes == ("CAMPAIGN_INACTIVE",)

    exhausted = load_fixture("decide_eligible.json")
    exhausted["campaign_id"] = "camp_exhausted"
    assert engine.decide(DecisionRequest.model_validate(exhausted)).reason_codes == ("BUDGET_EXHAUSTED",)


def test_viewability_uses_cached_slot_when_request_omits_it(engine: DecisionEngine) -> None:
    payload = load_fixture("decide_eligible.json")
    payload["inventory"]["slot_id"] = "slot_low_view"
    payload["inventory"]["viewability"] = None
    outcome = engine.decide(DecisionRequest.model_validate(payload))
    assert outcome.reason_codes == ("VIEWABILITY",)


def test_shaded_bid_below_floor(engine: DecisionEngine) -> None:
    payload = load_fixture("decide_eligible.json")
    payload["bid_cpm"] = 1.0
    payload["floor_cpm"] = 0.95
    payload["scores"]["quality"] = 0.52
    payload["scores"]["relevance"] = 0.1
    outcome = engine.decide(DecisionRequest.model_validate(payload))
    assert outcome.serve is False
    assert outcome.reason_codes[0] == "BID_SHADED_BELOW_FLOOR"
    assert "EDGE_BAND" in outcome.reason_codes


def test_log_only_campaign_does_not_serve(engine: DecisionEngine) -> None:
    payload = load_fixture("decide_eligible.json")
    payload["campaign_id"] = "camp_log_only"
    payload["user"]["device"] = "desktop"
    payload["scores"]["quality"] = 0.7
    outcome = engine.decide(DecisionRequest.model_validate(payload))
    assert outcome.decision == "log_only"
    assert outcome.serve is False
    assert outcome.reason_codes[0] == "LOG_ONLY"
    assert "SERVE_OK" in outcome.reason_codes


def test_cached_quality_used_when_score_omitted(engine: DecisionEngine) -> None:
    payload = load_fixture("decide_eligible.json")
    payload["scores"]["quality"] = None
    outcome = engine.decide(DecisionRequest.model_validate(payload))
    assert outcome.serve is True
    assert outcome.adjusted_bid_cpm == 2.64


async def test_model_fallback_is_gated_and_mockable(engine: DecisionEngine) -> None:
    request = DecisionRequest.model_validate(load_fixture("decide_edge_band.json"))
    deterministic = engine.decide(request)
    assert deterministic.serve is True
    assert "EDGE_BAND" in deterministic.reason_codes
    assert deterministic.model_used is False

    advised = await engine.decide_with_fallback(request)
    assert advised.model_used is True
    assert advised.decision == "suppress"
    assert advised.reason_codes[0] == "MODEL_SUPPRESS"


async def test_model_fallback_skipped_when_not_requested(engine: DecisionEngine) -> None:
    payload = load_fixture("decide_edge_band.json")
    payload["allow_model_fallback"] = False
    outcome = await engine.decide_with_fallback(DecisionRequest.model_validate(payload))
    assert outcome.model_used is False
    assert outcome.serve is True
