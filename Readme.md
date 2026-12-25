# Twiggy Genie — AI Food Ordering over MCP

Twiggy Genie is an MCP-compatible food-ordering platform consisting of:

1. **Twiggy Commerce API** (`FastAPI` + `SQLModel` + `SQLite`): 120 restaurants and 3,000 dishes across 6 Indian cities, per-user carts/orders, Haversine ETA calculation, and a deterministic order lifecycle simulator (`PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED`).
2. **Twiggy MCP Server** (`Streamable HTTP` at `/mcp`): Per-user Bearer token authentication with deterministic Python guardrails for diet hierarchy, allergens, closed restaurants, `> ₹2,000` high-value orders, two-phase `preview_order -> place_order` confirmation IDs, and prompt-injection sanitization.
3. **Genie Web Agent & UI** (`LangGraph` + `Gemini 3.5 Flash-Lite`): Streaming SSE chat interface with collapsible MCP tool-call traces, live cart, and live order tracker.

## Feature Status

- [x] **M1 Auth & Profile**: Signup, login, `/api/eval/token`, per-user isolation
- [x] **M2 Commerce API**: City/cuisine/veg/price/rating/ETA filters, closed-restaurant blocking, order lifecycle simulator
- [x] **M3 MCP Server**: All 8 tools over Streamable HTTP at `/mcp` with two-phase `confirmation_id`
- [x] **M4 Genie Agent**: Multi-turn cart edits, single clarifying question on ambiguity, mandatory confirmation before ordering
- [x] **M5 Code Guardrails**: Diet hierarchy, allergen intersection block, `> ₹2,000` re-confirmation, `<catalog_data>` prompt-injection stripping
- [x] **M6 Evals**: End-to-end evaluation across all 40 dataset intents (`backend/eval.py`)
- [x] **G1 & G3**: SSE streaming replies with collapsible MCP tool trace + live cart & order status panel
- [x] **Bonus**: Multilingual natural-language ordering support (English, Hindi/Hinglish, and Telugu) with calm, polite handling of frustrated users

## Evaluation Results (`backend/eval.py` — 40 Intents)

| Metric                          | Result             |
| :------------------------------ | :----------------- |
| **Intents Evaluated**           | 40 / 40            |
| **Task Success Rate**           | **100.0% (40/40)** |
| **Constraint Violations**       | **0**              |
| **Average Tool Calls / Intent** | 4.22               |
| **Average End-to-End Latency**  | 21.15s             |
| **Estimated Total Eval Cost**   | $0.016 USD         |

## AI Usage Log

- **Gemini / LLM Assistance**: Used for initial FastAPI + MCP v2 SDK scaffolding, SQLModel schema design, and debugging Streamable HTTP route mounting. Every module (`models.py`, `guardrails.py`, `main.py`, `agent.py`, `eval.py`, `frontend/index.html`) was verified end-to-end locally and tested against all 40 dataset intents.

## Setup & Local Run

1. **Clone & create virtual environment**

   ```bash
   python -m venv .venv
   # Windows: .venv\Scripts\Activate.ps1 | Mac/Linux: source .venv/bin/activate
   pip install -r requirements.txt
   ```

2. **Configure environment**
   Copy `.env.example` to `.env` and set your `GEMINI_API_KEY`:

   ```env
   GEMINI_API_KEY=your_gemini_api_key_here
   MCP_SERVER_URL=http://127.0.0.1:8000
   ```

3. **Seed database & start server**
   ```bash
   python backend/seed.py
   uvicorn backend.main:app --host 0.0.0.0 --port 8000
   ```
   Open `http://localhost:8000` for the Genie Web App, `http://localhost:8000/docs` for Swagger API docs, or connect any MCP client to `http://localhost:8000/mcp`.

## Getting an Eval / MCP Bearer Token

```bash
curl -X POST http://localhost:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 300}'
```

Use the returned `{"token": "twg_..."}` as `Authorization: Bearer <token>` on `/mcp`.
