from tests.conftest import load_fixture


async def test_health_reports_loaded_rules(client) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["campaigns_loaded"] >= 4
    assert body["gemini_mode"] == "off"
    assert body["pubsub_enabled"] is False
    assert body["latency_budget_ms"] == 80


async def test_rules_lists_campaign_ids(client) -> None:
    response = await client.get("/rules")
    assert response.status_code == 200
    body = response.json()
    assert "camp_brand_awareness" in body["campaign_ids"]
    assert body["campaigns_loaded"] == len(body["campaign_ids"])


async def test_decide_contract_for_eligible_request(client) -> None:
    response = await client.post("/decide", json=load_fixture("decide_eligible.json"))
    assert response.status_code == 200
    body = response.json()
    assert body["request_id"] == "req_eligible_1"
    assert body["serve"] is True
    assert body["decision"] in {"serve", "variant", "bid_adjust"}
    assert "SERVE_OK" in body["reason_codes"]
    assert body["model_used"] is False
    assert body["rule_version"]
    assert body["latency_ms"] >= 0
    assert body["variant_id"]


async def test_decide_rejects_invalid_payload(client) -> None:
    response = await client.post("/decide", json={"request_id": "bad"})
    assert response.status_code == 422


async def test_admin_token_protects_rules_when_configured() -> None:
    from httpx import ASGITransport, AsyncClient

    from app.config import Settings
    from app.main import create_app
    from tests.conftest import ROOT

    settings = Settings(
        rules_path=ROOT / "app" / "decision" / "default_rules.json",
        context_path=ROOT / "app" / "cache" / "default_context.json",
        admin_token="local-admin",
        gemini_mode="off",
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            denied = await client.get("/rules")
            assert denied.status_code == 401
            allowed = await client.get("/rules", headers={"X-Admin-Token": "local-admin"})
            assert allowed.status_code == 200
