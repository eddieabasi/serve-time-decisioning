from __future__ import annotations

import json
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.cache.context import load_context
from app.config import Settings
from app.decision.engine import DecisionEngine
from app.decision.gemini import MockAdvisor
from app.decision.rules import load_rules
from app.main import create_app
from app.models.schemas import DecisionRequest

FIXTURES = Path(__file__).parent / "fixtures"
ROOT = Path(__file__).resolve().parents[1]


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@pytest.fixture
def settings() -> Settings:
    return Settings(
        rules_path=ROOT / "app" / "decision" / "default_rules.json",
        context_path=ROOT / "app" / "cache" / "default_context.json",
        gemini_mode="off",
        pubsub_enabled=False,
        admin_token=None,
        secret_manager_enabled=False,
    )


@pytest.fixture
def engine(settings: Settings) -> DecisionEngine:
    return DecisionEngine(
        rules=load_rules(settings.rules_path),
        context=load_context(settings.context_path),
        advisor=MockAdvisor(),
        gemini_mode="mock",
    )


@pytest.fixture
def eligible_request() -> DecisionRequest:
    return DecisionRequest.model_validate(load_fixture("decide_eligible.json"))


@pytest.fixture
async def client(settings: Settings):
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as async_client:
            yield async_client
