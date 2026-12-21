# Implementation plan

The goal is to produce a working, understandable vertical slice at every stage. Avoid building the entire system in one large pass.

## Progress in this checkout

- Stage 0: backend/extension shell, environment settings and developer instructions are in place.
- Stage 1: dish/URL session API, provider-neutral recipe model, Gemini adapter, bounded page extraction and editable confirmation are implemented.
- Stage 2: deterministic ingredient scaling/conversion/pantry arithmetic, CRUD API, SQLAlchemy models and PostgreSQL Alembic migrations are implemented. API tests use isolated SQLite fixtures; a local or hosted PostgreSQL database is still needed to exercise the actual PostgreSQL connection.
- Stage 3: explicit workflow transitions, typed tool registry, state allowlists, bounded calls/timeouts and redacted tool invocation audit storage are implemented. Product discovery also runs a bounded agent loop (`Harness.run_agent`): the model requests one tool per step from the read-only tools the current state allows, each request is checked against the tool's schema, the loop stops at `finish` or after 4 steps, and the fixed pipeline fills any gap. The model never sees or changes workflow state, and every gate stays a user pause. Every step is a typed, masked event shown live in the Under the hood view and stored for replay.
- Stage 4: common adapter contract and fixture-backed Swiggy/Zepto catalogue search are implemented. This is mock-only; there is no live MCP connection.
- Stage 5: exact candidate/pack-count preview, explicit cart approval, mock cart update and read-back verification are implemented.
- Stage 6: separate approval bound to cart version, amount and delivery address; mock order status and duplicate-call idempotency are implemented. Delivery status is a mock `PLACED` result, not a real delivery.

The full local mock journey works in the extension. The checkout demo now includes simulated Cash on Delivery and UPI handoff choices; approval binds the selected mock method to the cart version, amount and address. It collects no payment details and does not place an order. Real retailer search/cart/checkout and delivery tracking still require approved live adapters. The current API uses a fixed `local-user` identity and is a local learning build, not a deployed multi-user service.

Each stage should have a learning demo and explanation. Use [LEARNING_GUIDE.md](LEARNING_GUIDE.md) alongside the acceptance criteria below.

## Stage 0 — Repository and local developer setup

**Build**
- Create a clear monorepo layout for the FastAPI backend and Chrome extension.
- Add environment configuration, linting/formatting, test commands and local development instructions.
- Add a minimal health endpoint and extension shell.

**Learn**
- Project structure, Python packaging, TypeScript build, extension Manifest V3, API contracts and developer tooling.

**Done when**
- Backend starts locally and `/health` responds.
- Extension loads unpacked in Chrome and opens its side panel.
- No secrets are committed; tests/lint commands are documented.

## Stage 1 — Dish or recipe URL to structured recipe

**Build**
- Side panel input for dish prompt or recipe URL.
- FastAPI session creation endpoint.
- Recipe extraction: schema.org Recipe JSON-LD first, page parsing fallback, then LLM extraction if required.
- Dish-to-recipe generation through provider-neutral LLM adapter.
- Pydantic recipe/ingredient schemas and UI review for title and servings.

**Learn**
- LLM prompt design, structured output, schema validation, model adapters, content scripts and browser-to-backend messaging.

**Done when**
- Both entry points return a validated recipe structure.
- Invalid/incomplete model output is handled safely.
- User can edit/confirm servings and recipe content.

## Stage 2 — Ingredient normalisation and pantry

**Build**
- Canonical ingredient model.
- Deterministic serving scaling and unit conversions where conversion is valid.
- PostgreSQL schema + Alembic migration.
- Pantry CRUD and missing-ingredient calculation.

**Learn**
- Typed Python services, database modelling, SQLAlchemy, migrations, state, persistence and internal tools.

**Done when**
- Serving scaling and supported unit conversions have tests.
- Pantry subtraction is traceable and does not silently discard uncertain matches.
- User can correct pantry quantity and missing-item results.

## Stage 3 — Agent harness and tool registry

**Build**
- Explicit workflow state machine.
- Tool registry with typed schemas, permission metadata and safe handlers.
- Bounded LLM/tool execution loop with step limits, timeouts and safe error handling.
- Tool invocation and workflow audit metadata.

**Learn**
- Agent harness, tool calling, context construction, orchestration, validation, state transitions, observability and evaluations.

**Done when**
- Agent can invoke only tools allowed for the current state.
- Tool arguments/results are validated.
- Max-steps and timeouts prevent runaway loops.
- Unit tests cover valid and invalid transitions.

## Stage 4 — Retailer search (Swiggy first, then Zepto)

**Build**
- Common retailer adapter interface.
- Mock adapter and fixtures first.
- Verify current official Swiggy Instamart MCP access/authentication requirements and implement only with approved access.
- Investigate Zepto MCP access, OAuth redirect support and terms; implement behind the same interface once verified.
- Search products for missing ingredients and show candidates with pack sizes/variants.

**Learn**
- MCP clients and servers, tool discovery/calls, OAuth, adapter pattern, external API contracts and integration testing.

**Done when**
- The same internal search operation works with mock adapters and the approved live adapter.
- User chooses one retailer for a session.
- Ambiguous product matches require user selection.
- No price comparison logic is present.

## Stage 5 — Cart update and verification

**Build**
- Product selection UI and cart approval event.
- Retailer add-to-cart tool.
- Cart read-back and reconciliation against requested selections.
- Clear handling for unavailable, changed or rejected products.

**Learn**
- Side-effecting tools, verification, idempotency, retries, external state reconciliation and approval gates.

**Done when**
- No cart mutation occurs until the user approves exact items and quantities.
- App reads the retailer cart after mutation and shows the actual result.
- Failure paths do not cause duplicate additions where the retailer supports idempotency or reconciliation.

## Stage 6 — Explicit checkout approval and order status

**Build**
- Final cart summary with delivery details and current payable total.
- Approval bound to cart version/summary and exact address/amount.
- Revalidation immediately before checkout.
- Checkout and order status only through an approved retailer integration.

**Learn**
- Human-in-the-loop execution, high-impact action controls, audit trails, idempotency and recovery from ambiguous outcomes.

**Done when**
- Checkout is technically blocked without fresh approval.
- Stale approval is rejected if cart, address or amount changes.
- Timeout recovery checks order status before retrying.
- Automated tests use mock tools only and never place real orders.

## First coding task for Codex

Start with Stage 0 only. Inspect the repository and design docs, propose the exact folder layout and dependencies, then implement the minimum runnable skeleton. Do not jump directly to live Swiggy or Zepto integration. Do not generate credentials or assume production access.
