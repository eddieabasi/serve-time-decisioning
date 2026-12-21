"""Optional Gemini advisor, gated off the default serve path.

The primary decision never waits on a model. Callers may opt in with
allow_model_fallback when the quality score sits in the campaign edge band.
Mock mode is deterministic. Live mode uses a short timeout and falls back
to the deterministic decision if the call fails.
"""

from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request
from typing import Literal, Protocol

from app.models.schemas import DecisionRequest

Advice = Literal["serve", "suppress"]


class GeminiAdvisor(Protocol):
    async def advise(self, request: DecisionRequest) -> Advice: ...


class OffAdvisor:
    async def advise(self, request: DecisionRequest) -> Advice:
        raise RuntimeError("Gemini advisor is disabled")


class MockAdvisor:
    """Deterministic stand-in used by tests and local latency runs."""

    async def advise(self, request: DecisionRequest) -> Advice:
        relevance = request.scores.relevance
        if relevance is not None and relevance < 0.35:
            return "suppress"
        return "serve"


class LiveAdvisor:
    def __init__(self, api_key: str, model: str, timeout_ms: int) -> None:
        self._api_key = api_key
        self._model = model
        self._timeout_s = max(timeout_ms, 1) / 1000.0

    async def advise(self, request: DecisionRequest) -> Advice:
        return await asyncio.wait_for(
            asyncio.to_thread(self._call, request),
            timeout=self._timeout_s,
        )

    def _call(self, request: DecisionRequest) -> Advice:
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self._model}:generateContent?key={self._api_key}"
        )
        prompt = (
            "Return only the word serve or suppress. "
            f"quality={request.scores.quality} relevance={request.scores.relevance} "
            f"flags={request.inventory.brand_safety_flags}"
        )
        body = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8")
        http_request = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(http_request, timeout=self._timeout_s) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise RuntimeError("gemini request failed") from exc
        text = (
            payload.get("candidates", [{}])[0]
            .get("content", {})
            .get("parts", [{}])[0]
            .get("text", "")
            .strip()
            .lower()
        )
        if "suppress" in text:
            return "suppress"
        return "serve"


def build_advisor(mode: str, api_key: str | None, model: str, timeout_ms: int) -> GeminiAdvisor:
    if mode == "mock":
        return MockAdvisor()
    if mode == "live":
        if not api_key:
            raise RuntimeError("GEMINI_MODE=live requires GEMINI_API_KEY")
        return LiveAdvisor(api_key=api_key, model=model, timeout_ms=timeout_ms)
    return OffAdvisor()
