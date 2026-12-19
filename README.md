# claims-assistant

AI claims assistant: a policyholder files an insurance claim in one conversation, and hard cases go to an adjuster. Built with LangGraph, using GLM-4.6 through its OpenAI-compatible API.

The scope and guardrails come from [docs/decisions.md](docs/decisions.md).

## Setup

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows  (macOS/Linux: source .venv/bin/activate)
pip install -e ".[dev]"
cp .env.example .env             # then set GLM_API_KEY
```

## Run

```bash
python -m claims_assistant --policyholder PH-001
```

### Web UI and HTTP API

```bash
uvicorn claims_assistant.api:app --reload
```

Open http://127.0.0.1:8000 for the chat page. API docs are at http://127.0.0.1:8000/docs.

```bash
curl -X POST http://127.0.0.1:8000/chat \
  -H "Content-Type: application/json" -H "X-Policyholder-Id: PH-001" \
  -d '{"message": "A pipe burst in my kitchen. Policy HOME-2001."}'
```

Send the returned `thread_id` with the next message to continue the same conversation. `GET /records` lists the claims and escalations created so far (demo only).

Demo data is in [claims_assistant/store.py](claims_assistant/store.py). All policies are homeowners policies (no auto, condo or renters). Every policy covers the house, belongings, fire and smoke, lightning, falling objects and vandalism. On top of that, `PH-001` has `HOME-2001` (main home, adds water, wind/hail and snow/ice damage) and `HOME-2002` (second home, adds theft and liability), both active. `PH-002` has `HOME-2003` (adds water and liability), which has lapsed. No policy covers flood or earthquake, so those claims always go to an adjuster.

## Test

```bash
pytest
```

The tests use a scripted model, so they need no API key.

## Layout

| File | Purpose |
|---|---|
| `claims_assistant/config.py` | Loads settings from `.env` (GLM key, base URL, model, approval threshold) |
| `claims_assistant/llm.py` | `ChatOpenAI` pointed at GLM |
| `claims_assistant/tools.py` | `lookup_policy`, `create_draft_claim`, `escalate_to_adjuster`. The $5,000 rule is enforced here |
| `claims_assistant/agent.py` | LangGraph model ⇄ tools loop |
| `claims_assistant/prompts.py` | System prompt |
| `claims_assistant/store.py` | In-memory policy and claims store (stand-in for real systems) |
| `claims_assistant/cli.py` | Terminal chat |
| `claims_assistant/api.py` | FastAPI server: `POST /chat`, `GET /records`, serves the chat page |
| `claims_assistant/static/index.html` | Browser chat UI that calls `POST /chat` |
