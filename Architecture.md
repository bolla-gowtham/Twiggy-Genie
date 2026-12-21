## 1. High-Level Architecture

```mermaid
flowchart TD
    UI["Genie Web App (frontend/index.html)"] <-->|SSE & REST| API["FastAPI Server (/api/*)"]
    MCPClient["External MCP Clients (Claude / Cursor / Inspector)"] <-->|Streamable HTTP + Bearer Token| MCP["Twiggy MCP Server (/mcp)"]
    API --> Agent["LangGraph Agent (Gemini 3.5 Flash-Lite)"]
    Agent <-->|Tool Calls| MCP
    MCP --> Guardrails["Deterministic Python Guardrails (Diet, Allergens, Closed, >₹2000, Confirmation ID)"]
    Guardrails --> DB[("SQLite + SQLModel (twiggy.db)")]
```

## 2. Data Model (`backend/models.py`)

- **`User`**: `id`, `email`, `password_hash`, `token` (Bearer auth), `city`, `address`, `lat`, `lng`, `diet` (`veg` | `jain` | `eggetarian` | `nonveg`), `allergens` (JSON list), `budget`.
- **`Restaurant`**: `id` (`R001`–`R120`), `name`, `city`, `cuisine`, `description`, `lat`, `lng`, `rating`, `open_hours`, `is_open`, `price_band` (`1`–`4`).
- **`Dish`**: `id` (`D0001`–`D3000`), `restaurant_id`, `name`, `veg_type`, `jain_friendly`, `spice_level` (`1`–`5`), `allergens` (JSON list), `price`, `prep_minutes`, `rating`.
- **`CartItem`**: Per-user isolated cart rows (`user_id`, `restaurant_id`, `dish_id`, `quantity`).
- **`OrderConfirmation`**: Short-lived two-phase commit record (`id`, `user_id`, `cart_hash`, `total_amount`, `requires_high_value_ack`, `expires_at`).
- **`Order`**: Persisted order (`id`, `user_id`, `restaurant_id`, `items` snapshot, `total_amount`, `status`, `created_at`).

## 3. Key Engineering Trade-offs & Walkthrough Notes

1. **Why `confirmation_id` lives in backend DB code (not just prompt memory)**:
   LLMs can hallucinate user approval or be manipulated via prompt injections in restaurant descriptions to call `place_order` directly. By requiring a server-generated `CONF-...` ID from `preview_order`—bound to `user_id`, a SHA-256 `cart_hash`, and a 5-minute TTL—`place_order` is cryptographically/statefully impossible to execute without a prior preview of that exact cart.
2. **How Genie decides to clarify vs. act**:
   The LangGraph system prompt instructs the model to ask **one** concise clarifying question whenever a request lacks actionable constraints (e.g., _"something nice"_ with no cuisine, dish, or flavor cue), while acting immediately via `search_restaurants` -> `get_menu` -> `add_to_cart` -> `preview_order` when concrete constraints are present—always pausing before `place_order`.
3. **Deterministic Order Lifecycle Simulator**:
   Instead of fragile background threads that break across restarts, `_compute_order_status()` derives status deterministically from elapsed seconds since `created_at` (`PLACED` -> `ACCEPTED` -> `PREPARING` -> `OUT_FOR_DELIVERY` -> `DELIVERED`) unless cancelled before dispatch.
4. **Eval Insight & Optimization**:
   During evaluation across all 40 intents (`100%` pass rate, `0` constraint violations), broad queries like _"a dessert under 150"_ initially triggered up to 19 sequential `get_menu` calls across restaurants. Passing `max_price` directly into `get_menu` and sorting candidate restaurants by `price_band` reduced average tool calls to `4.22` per intent.
