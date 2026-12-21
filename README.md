# Low-Latency Serve-Time Decisioning Service

This service makes impression-time serve decisions under a tight latency budget. A caller sends a small Trusted Match-style request: a hashed user match key, inventory attributes, a campaign id, a bid, a floor, and optional precomputed scores. The service returns `serve`, `suppress`, `variant`, `bid_adjust`, or `log_only`, plus explicit reason codes.

The hot path uses in-memory rules and cached context only. Gemini is off by default and can run only when a request opts into fallback on a quality-score edge band.

## Latency design

Documented local target: **p99 under 50 ms** for the engine, and **p99 under 100 ms** for `POST /decide` on a local process. A 2,000-call engine sample on this implementation measured p50 0.006 ms and p99 0.008 ms. The HTTP budget is wider because it includes JSON validation and the ASGI stack.

Design choices that keep the request path thin:

- Rules and precomputed context load once at startup into dictionaries.
- `DecisionEngine.decide` is synchronous and does no file, network, or model I/O.
- Brand-safety flags, frequency, viewability, and quality fall back to the startup cache when the request omits them.
- Decision logs are enqueued with `put_nowait`. A full queue drops the log instead of delaying the response.
- Pub/Sub and Secret Manager clients are imported only when those features are enabled.
- Gemini runs only if `GEMINI_MODE` is `mock` or `live` **and** the request sets `allow_model_fallback` **and** the quality score sits inside the campaign edge band. A model failure keeps the deterministic decision and adds `MODEL_UNAVAILABLE`.
- The container runs one uvicorn worker. Cloud Run concurrency, not extra processes, absorbs parallel impressions.

Trade-off: cached frequency and scores can be slightly stale. The request may override frequency and quality when the caller has a fresher value. That keeps the impression path inside the budget.

## Decision order

The engine stops at the first hard suppress:

1. `CAMPAIGN_NOT_FOUND`
2. `CAMPAIGN_INACTIVE`
3. `BUDGET_EXHAUSTED`
4. `BRAND_SAFETY` (request flags union cached slot flags)
5. `TARGETING_GEO`
6. `TARGETING_DEVICE`
7. `FREQUENCY_CAP`
8. `BELOW_FLOOR`
9. `VIEWABILITY`
10. `QUALITY_THRESHOLD`
11. `BID_SHADED_BELOW_FLOOR` after a quality-based shade

A passing request can also return `EDGE_BAND`, `VARIANT_SELECTED`, `BID_ADJUSTED`, `SCORE_DEFAULTED`, and `SERVE_OK`. Campaigns in `log_only` mode return decision `log_only` with `serve: false` and reason `LOG_ONLY`, while still recording the evaluation codes.

Variant choice is sticky: SHA-256 of `match_key:campaign_id` selects among variants whose `min_relevance` the score meets.

## API

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/decide` | Serve-time decision |
| `GET` | `/health` | Liveness plus loaded rule version |
| `GET` | `/rules` | Campaign ids. Requires `X-Admin-Token` when `ADMIN_TOKEN` is set |

### Example request

```bash
curl -s http://127.0.0.1:8080/decide \
  -H 'content-type: application/json' \
  -d @tests/fixtures/decide_eligible.json
```

### Example response

```json
{
  "request_id": "req_eligible_1",
  "decision": "bid_adjust",
  "serve": true,
  "variant_id": "v_control",
  "bid_adjustment": 1.1,
  "adjusted_bid_cpm": 2.64,
  "reason_codes": ["BID_ADJUSTED", "SERVE_OK"],
  "latency_ms": 0.259,
  "model_used": false,
  "rule_version": "2026-12-21.1"
}
```

`variant_id` depends on the sticky hash, so a given match key always receives the same eligible variant. For `mk_alice` on `camp_brand_awareness`, that hash selects `v_control`. `decision` is `bid_adjust` when the default variant wins and the bid multiplier is not 1.0. A non-default variant returns `decision: "variant"` and includes `VARIANT_SELECTED`.

## Local setup

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync --group dev
cp .env.example .env
uv run uvicorn app.main:app --host 127.0.0.1 --port 8080
```

```bash
uv run pytest
```

The suite covers rule loading, reason codes, edge cases, the HTTP contract, a full decide storyboard, non-blocking log emission, and latency assertions.

## Configuration

See `.env.example`. No secret belongs in the repository.

| Variable | Default | Role |
| --- | --- | --- |
| `GEMINI_MODE` | `off` | `off`, `mock`, or `live` |
| `GEMINI_API_KEY` | unset | Injected from Secret Manager in production |
| `GEMINI_TIMEOUT_MS` | `15` | Live fallback timeout |
| `PUBSUB_ENABLED` | `false` | Async decision logs |
| `PUBSUB_TOPIC` | `serve-decisions` | Log topic |
| `GCP_PROJECT` | unset | Required when Pub/Sub is enabled |
| `ADMIN_TOKEN` | unset | Protects `GET /rules` when set |
| `SECRET_MANAGER_ENABLED` | `false` | Startup-only secret fetch; never used on `/decide` |
| `LATENCY_BUDGET_MS` | `80` | Reported by `/health` |

Install the optional GCP clients only in the deploy image that needs them:

```bash
uv sync --extra gcp
```

## Security and zero trust

- The runtime identity is a dedicated Cloud Run service account with least privilege.
- Grant `roles/pubsub.publisher` on the decision topic only.
- Grant `roles/secretmanager.secretAccessor` on the specific Gemini secret only.
- Do not grant project Editor, Owner, or broad Pub/Sub admin roles.
- Keep the Cloud Run service `--no-allow-unauthenticated`. Callers use an identity token. Ingress can stay internal or internal-and-load-balancer.
- Prefer Direct VPC egress or a Serverless VPC Access connector with a default-deny egress firewall. Allow Private Google Access to Pub/Sub and Secret Manager. Allow the Gemini API only if `GEMINI_MODE=live`.
- The decide payload uses a hashed `match_key`. Do not log raw user identifiers.
- `GET /rules` should set `ADMIN_TOKEN` outside local development.

## GCP deployment samples

These commands are documentation. This MVP does not create Cloud Run, Pub/Sub, Secret Manager, or Artifact Registry resources.

```bash
PROJECT_ID=your-project
REGION=us-central1
SERVICE=serve-time-decisioning

gcloud config set project "$PROJECT_ID"

gcloud artifacts repositories create serve-time-decisioning \
  --repository-format=docker \
  --location="$REGION"

gcloud pubsub topics create serve-decisions

printf '%s' "$GEMINI_API_KEY" | gcloud secrets create gemini-api-key --data-file=-

gcloud iam service-accounts create serve-decisioning-rt \
  --display-name="Serve-time decisioning runtime"

gcloud pubsub topics add-iam-policy-binding serve-decisions \
  --member="serviceAccount:serve-decisioning-rt@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/pubsub.publisher"

gcloud secrets add-iam-policy-binding gemini-api-key \
  --member="serviceAccount:serve-decisioning-rt@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/secretmanager.secretAccessor"

gcloud builds submit --config cloudbuild.yaml

gcloud run deploy "$SERVICE" \
  --image="${REGION}-docker.pkg.dev/${PROJECT_ID}/serve-time-decisioning/${SERVICE}:latest" \
  --region="$REGION" \
  --service-account="serve-decisioning-rt@${PROJECT_ID}.iam.gserviceaccount.com" \
  --no-allow-unauthenticated \
  --cpu=1 \
  --memory=512Mi \
  --concurrency=80 \
  --min-instances=1 \
  --max-instances=20 \
  --cpu-boost \
  --timeout=10s \
  --set-env-vars=ENVIRONMENT=prod,GEMINI_MODE=off,PUBSUB_ENABLED=true,GCP_PROJECT="$PROJECT_ID" \
  --set-secrets=GEMINI_API_KEY=gemini-api-key:latest
```

Cloud Run settings that help latency:

- `min-instances=1` avoids a cold start on the first impression after idle.
- `--cpu-boost` shortens startup CPU throttling.
- `concurrency=80` fits a CPU-light handler on 1 vCPU.
- `memory=512Mi` is enough for rules, cache, and one worker.
- `timeout=10s` is far above the decision budget and still bounds stuck requests.
- Keep `GEMINI_MODE=off` in production until fallback quality is measured.

`cloudbuild.yaml` builds the image, pushes it, and deploys with the same latency settings. A Cloud Build trigger can watch `main`:

```bash
gcloud builds triggers create github \
  --repo-name=serve-time-decisioning \
  --repo-owner=eddieabasi \
  --branch-pattern='^main$' \
  --build-config=cloudbuild.yaml
```

Creating that trigger and running the build spends money. Leave it uncreated until a project is approved.

## Container

The Dockerfile is a two-stage slim image. The builder installs locked runtime dependencies with uv. The runtime image copies the virtualenv, runs as uid 10001, and starts one uvicorn worker on `$PORT`.

```bash
docker build -t serve-time-decisioning .
docker run --rm -p 8080:8080 serve-time-decisioning
```

## Contribution workflow

- `main` is the protected branch.
- Use a focused branch and a pull request. Do not merge from an automation account unless a human asks.
- Use conventional commits, for example:
  - `feat: implement core serve decision rules`
  - `feat: add low-latency decide endpoint`
  - `test: add decision storyboard and edge cases`
  - `chore: optimize Dockerfile for Cloud Run cold starts`
  - `docs: document latency budget and example request`
- Run `uv run pytest` before opening the pull request.

## Project layout

```
app/
  main.py
  api/decide.py
  decision/engine.py
  decision/rules.py
  models/schemas.py
  cache/context.py
  logging/emitter.py
tests/
  unit/
  integration/
  fixtures/
```
