"""Full decide-path storyboard for one impression opportunity.

The storyboard walks a buyer through the same slot as context changes:
eligible serve, brand-safety suppress, floor suppress, frequency cap,
log-only shadow, and a gated model fallback that stays off unless requested.
"""

from app.config import Settings
from app.main import create_app
from httpx import ASGITransport, AsyncClient
from tests.conftest import ROOT, load_fixture


async def test_serve_time_storyboard(client) -> None:
    eligible = await client.post("/decide", json=load_fixture("decide_eligible.json"))
    assert eligible.status_code == 200
    served = eligible.json()
    assert served["serve"] is True
    assert "SERVE_OK" in served["reason_codes"]
    assert served["adjusted_bid_cpm"] == 2.64

    unsafe = await client.post("/decide", json=load_fixture("decide_brand_safety.json"))
    assert unsafe.json()["reason_codes"][0] == "BRAND_SAFETY"
    assert unsafe.json()["serve"] is False

    floor = await client.post("/decide", json=load_fixture("decide_below_floor.json"))
    assert floor.json()["reason_codes"] == ["BELOW_FLOOR"]

    capped_payload = load_fixture("decide_eligible.json")
    capped_payload["request_id"] = "req_capped"
    capped_payload["user"]["match_key"] = "mk_capped"
    capped = await client.post("/decide", json=capped_payload)
    assert capped.json()["reason_codes"] == ["FREQUENCY_CAP"]

    shadow = load_fixture("decide_eligible.json")
    shadow["request_id"] = "req_shadow"
    shadow["campaign_id"] = "camp_log_only"
    shadow["user"]["device"] = "desktop"
    shadow["scores"]["quality"] = 0.66
    logged = await client.post("/decide", json=shadow)
    body = logged.json()
    assert body["decision"] == "log_only"
    assert body["serve"] is False
    assert body["reason_codes"][0] == "LOG_ONLY"

    edge = await client.post("/decide", json=load_fixture("decide_edge_band.json"))
    edge_body = edge.json()
    assert edge_body["serve"] is True
    assert edge_body["model_used"] is False
    assert "EDGE_BAND" in edge_body["reason_codes"]


async def test_storyboard_model_fallback_when_mock_enabled() -> None:
    settings = Settings(
        rules_path=ROOT / "app" / "decision" / "default_rules.json",
        context_path=ROOT / "app" / "cache" / "default_context.json",
        gemini_mode="mock",
        pubsub_enabled=False,
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post("/decide", json=load_fixture("decide_edge_band.json"))
            body = response.json()
            assert body["model_used"] is True
            assert body["decision"] == "suppress"
            assert body["reason_codes"][0] == "MODEL_SUPPRESS"
