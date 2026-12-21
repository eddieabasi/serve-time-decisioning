import statistics
import time

from app.models.schemas import DecisionRequest
from tests.conftest import load_fixture


def test_engine_p99_stays_inside_local_budget(engine, eligible_request: DecisionRequest) -> None:
    samples: list[float] = []
    for _ in range(400):
        started = time.perf_counter()
        engine.decide(eligible_request)
        samples.append((time.perf_counter() - started) * 1000.0)
    samples.sort()
    p99 = samples[int(len(samples) * 0.99) - 1]
    assert p99 < 10.0, f"engine p99 {p99:.3f} ms exceeded 10 ms"


async def test_decide_http_p99_stays_inside_documented_budget(client) -> None:
    payload = load_fixture("decide_eligible.json")
    samples: list[float] = []
    for index in range(80):
        payload["request_id"] = f"req_lat_{index}"
        started = time.perf_counter()
        response = await client.post("/decide", json=payload)
        samples.append((time.perf_counter() - started) * 1000.0)
        assert response.status_code == 200
        assert response.json()["serve"] is True
    p99 = statistics.quantiles(samples, n=100)[98]
    assert p99 < 100.0, f"HTTP p99 {p99:.3f} ms exceeded 100 ms"
