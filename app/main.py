"""FastAPI application factory.

Startup loads rules and context into memory and starts the async log
emitter. Request handlers do not read configuration files.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.decide import router
from app.cache.context import load_context
from app.config import Settings, get_settings
from app.decision.engine import DecisionEngine
from app.decision.gemini import build_advisor
from app.decision.rules import load_rules
from app.logging.emitter import DecisionEmitter, PubSubSink, StdoutSink
from app.secrets import read_secret


def _configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        _configure_logging(resolved.log_level)
        api_key = resolved.gemini_api_key
        if (
            resolved.secret_manager_enabled
            and resolved.gemini_api_key_secret
            and not api_key
        ):
            api_key = read_secret(resolved.gemini_api_key_secret)

        rules = load_rules(resolved.rules_path)
        context = load_context(resolved.context_path)
        advisor = build_advisor(
            resolved.gemini_mode,
            api_key,
            resolved.gemini_model,
            resolved.gemini_timeout_ms,
        )
        engine = DecisionEngine(
            rules=rules,
            context=context,
            advisor=advisor,
            gemini_mode=resolved.gemini_mode,
        )
        if resolved.pubsub_enabled:
            if not resolved.gcp_project:
                raise RuntimeError("PUBSUB_ENABLED requires GCP_PROJECT")
            sink = PubSubSink(resolved.gcp_project, resolved.pubsub_topic)
        else:
            sink = StdoutSink()
        emitter = DecisionEmitter(sink)
        emitter.start()

        app.state.settings = resolved
        app.state.engine = engine
        app.state.emitter = emitter
        try:
            yield
        finally:
            await emitter.stop()

    app = FastAPI(
        title=resolved.app_name,
        version="0.1.0",
        lifespan=lifespan,
    )
    app.include_router(router)
    return app


app = create_app()
