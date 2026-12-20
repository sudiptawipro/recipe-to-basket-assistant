# Technical design — Recipe-to-Basket Assistant

**Status:** Proposed design for the first implementation. This document is the source of truth for architecture decisions unless a later decision record supersedes it.

## 1. Design goals

- Make the dish-to-basket journey understandable, testable and incremental.
- Teach agentic AI concepts through working product features: structured LLM output, tool calling, state, MCP, orchestration, verification and human approval.
- Keep the model's reasoning separate from deterministic business logic.
- Support more than one retailer without coupling the agent to retailer-specific APIs.
- Make external side effects explicit, auditable and user-approved.
- Start with mock integrations so core development does not depend on retailer production access.

## 2. High-level architecture

```mermaid
flowchart LR
    U[User] --> CE[Chrome Extension<br/>Side panel + content script]
    CE --> API[FastAPI application]
    API --> WF[Recipe-to-Basket Workflow]
    WF <--> AH[Agent Harness]
    AH <--> LLM[LLM Provider Adapter]
    AH --> TR[Typed Tool Registry]
    TR --> RS[Recipe and Ingredient Services]
    TR --> PS[Pantry Service]
    TR --> DB[(PostgreSQL)]
    TR --> RA[Retailer Adapter Interface]
    RA --> SM[Swiggy Instamart MCP Client]
    RA --> ZM[Zepto MCP Client]
    SM --> S[Swiggy MCP Server]
    ZM --> Z[Zepto MCP Server]
    WF --> AP[Approval / Policy Gate]
    AP --> CE
```

### Component responsibilities

| Component | Responsibility | Must not do |
|---|---|---|
| Chrome extension | Collect user input, display recipe/ingredient/product review, collect confirmations | Hold retailer passwords, payment credentials, or MCP secrets; implement business rules |
| FastAPI | Authentication, API boundary, validation, orchestration entry point | Expose arbitrary tool execution |
| Recipe service | Parse recipe pages, create structured recipe, scale servings, normalise ingredients | Make live stock or retailer price claims |
| Pantry service | Read/update pantry and calculate known missing quantities | Let the LLM run unrestricted SQL |
| Agent harness | Supply context, expose allowed tools, execute/validate calls, enforce limits and workflow states | Trust model output without validation |
| Tool registry | Define names, schemas, permissions and handlers | Allow tools outside the current workflow state |
| Retailer adapters | Translate common operations into retailer-specific MCP tools and schemas | Leak retailer-specific schema into domain logic |
| PostgreSQL | Persist users, pantry, recipes, sessions, approvals and order references | Store raw passwords, OTPs or payment credentials |
| LLM adapter | Provider-neutral structured generation and interpretation | Be source of truth for arithmetic, stock, cart total or order state |

## 3. Proposed repository layout

```text
recipe-to-basket-assistant/
├── AGENTS.md
├── README.md
├── docs/
├── apps/
│   ├── api/                 # Python FastAPI backend
│   │   ├── app/
│   │   │   ├── api/         # HTTP routes and dependencies
│   │   │   ├── agent/       # Harness, workflow, state and tool registry
│   │   │   ├── domain/      # Domain models and services
│   │   │   ├── integrations/# LLM and retailer adapters
│   │   │   ├── persistence/ # SQLAlchemy models and repositories
│   │   │   └── config.py
│   │   ├── migrations/      # Alembic migrations
│   │   └── tests/
│   └── extension/           # Chrome Manifest V3 + TypeScript
│       ├── src/
│       │   ├── sidepanel/
│       │   ├── content/
│       │   ├── background/
│       │   └── shared/
│       └── tests/
├── .env.example
└── .gitignore
```

Do not create the full structure in one pass. Create folders as the implementation stages need them.

## 4. Main workflow

The primary workflow is dish-first. Recipe URL clipping enters at the recipe extraction point and then follows the same path.

```mermaid
sequenceDiagram
    actor User
    participant Ext as Chrome Extension
    participant API as FastAPI
    participant WF as Workflow / Harness
    participant LLM as LLM Adapter
    participant DB as PostgreSQL
    participant MCP as Retailer MCP Adapter

    User->>Ext: Describe dish or paste recipe URL
    Ext->>API: Start recipe-to-basket session
    API->>WF: Create workflow context
    WF->>LLM: Extract or generate structured recipe
    LLM-->>WF: Recipe JSON
    WF->>WF: Validate, scale and normalise ingredients
    WF-->>Ext: Show recipe and ingredient list
    User->>Ext: Confirm servings and ingredients
    Ext->>API: Confirm ingredients
    API->>DB: Read pantry
    DB-->>API: Pantry items
    API-->>Ext: Show missing ingredients
    User->>Ext: Choose retailer and confirm product search
    Ext->>API: Search selected retailer
    API->>MCP: Search catalogue via MCP tool calls
    MCP-->>API: Product candidates
    API-->>Ext: Show product matches
    User->>Ext: Confirm exact products to add
    Ext->>API: Approve cart update
    API->>MCP: Add selected items to cart
    MCP-->>API: Cart mutation result
    API->>MCP: Read cart again
    MCP-->>API: Verified cart + current total
    API-->>Ext: Show final basket and payable amount
    User->>Ext: Explicitly approve order
    Ext->>API: Submit approval token / decision
    API->>MCP: Revalidate cart, then checkout
    MCP-->>API: Order result
    API-->>Ext: Confirmation / status
```

## 5. Agent harness design

The harness is application code around the LLM. It is responsible for safe tool access and predictable execution. The LLM is not the harness.

### Harness responsibilities

1. Build model context from the user's request, confirmed recipe, pantry summary, selected retailer and workflow state.
2. Provide only the tools allowed at the current state.
3. Validate model-requested tool names and arguments against typed schemas.
4. Execute the tool handler (internal Python function or MCP client call).
5. Validate and normalise tool results before returning them to the model/UI.
6. Persist workflow progress and tool-call metadata.
7. Enforce maximum tool calls, timeouts, retry policies and allowed state transitions.
8. Pause for user input/approval at required gates.
9. Redact secrets and personal data from logs.

### Initial workflow states

- `REQUEST_RECEIVED`
- `RECIPE_READY`
- `INGREDIENTS_AWAITING_CONFIRMATION`
- `INGREDIENTS_CONFIRMED`
- `PANTRY_CHECKED`
- `RETAILER_SELECTED`
- `PRODUCTS_AWAITING_CONFIRMATION`
- `PRODUCTS_CONFIRMED`
- `CART_UPDATED`
- `CART_VERIFIED`
- `AWAITING_ORDER_APPROVAL`
- `ORDER_SUBMITTED`
- `ORDER_CONFIRMED`
- `FAILED` / `CANCELLED`

Transitions must be explicit and validated in Python. Do not ask the LLM to freely choose or mutate workflow state.

### Tool permission by stage

| Stage | Allowed tools | Disallowed actions |
|---|---|---|
| Recipe preparation | `extract_recipe`, `generate_recipe`, `scale_recipe`, `normalise_ingredients` | Retailer cart or checkout |
| Pantry check | `get_pantry`, `calculate_missing_ingredients` | Retailer writes |
| Product discovery | `retailer_search_products`, `get_serviceability` | Cart mutation, checkout |
| After product confirmation | `retailer_add_to_cart`, `retailer_get_cart` | Checkout |
| After final order approval | `retailer_get_cart`, `retailer_checkout`, `retailer_get_order_status` | Any unapproved amount/address change |

The backend must enforce these permissions independently of prompt wording.

## 6. Tool calling and MCP

### Tool calling

A tool is a typed, named capability made available to the agent, for example `get_pantry` or `retailer_search_products`.

Typical execution loop:

1. Backend sends the user goal, current context and allowed tool schemas to the model.
2. Model returns either a user-facing response or a structured request to call a tool.
3. Harness checks the tool is allowed in this workflow state.
4. Harness validates arguments using Pydantic/JSON Schema.
5. Harness executes the tool handler.
6. Harness validates the result and appends it to the workflow context.
7. Model continues or asks the user a question.

The model does not execute code or connect to the database directly.

### MCP

Model Context Protocol is a standard client/server protocol for exposing tools and context to AI applications. In this application:

- The backend acts as an MCP client.
- Swiggy Instamart and Zepto integrations are external MCP servers where available and authorised.
- An adapter discovers and calls the retailer's MCP tools.
- The agent sees our stable internal tool contract; it should not need to understand each retailer's raw MCP schema.

MCP is the connection protocol, not the LLM and not the agent harness.

### Internal tool contracts (initial proposal)

| Tool | Purpose | Side effect |
|---|---|---|
| `extract_recipe(url)` | Extract a recipe from a page | No |
| `generate_recipe(dish, servings, preferences)` | Generate structured recipe | No |
| `normalise_ingredients(items)` | Canonicalise ingredient names and units | No |
| `scale_recipe(recipe, servings)` | Scale ingredient quantities | No |
| `get_pantry(user_id)` | Read pantry inventory | No |
| `calculate_missing_ingredients(ingredients, pantry)` | Calculate shopping needs | No |
| `retailer_search_products(retailer, query, location)` | Search selected retailer catalogue | No |
| `retailer_add_to_cart(retailer, selections, approval_id)` | Add confirmed products | Yes — explicit approval required |
| `retailer_get_cart(retailer)` | Read actual retailer cart and current bill | No |
| `retailer_checkout(retailer, approval_id, cart_version)` | Place the approved order | Yes — separate fresh approval required |
| `retailer_get_order_status(retailer, order_id)` | Retrieve order status | No |

Tool schemas must be versioned/tested. Do not pass arbitrary retailer tool names from model output directly to MCP.

## 7. Ingredient and product data

### Canonical ingredient record

At minimum:
- `canonical_name` (e.g. `coconut milk`)
- `quantity` (decimal where possible)
- `unit` (g, kg, ml, l, piece, clove, tbsp, tsp, etc.)
- `optional` (boolean)
- `preparation_note` (e.g. chopped, minced)
- `source_text` (original ingredient line for traceability)

Use decimal arithmetic for quantities where practical. Unit conversion must be deterministic and tested. Do not silently convert between mass and volume without ingredient-specific density data.

### Product candidate

At minimum:
- retailer product ID
- display name and brand (if available)
- pack size / pack unit
- availability indicator from retailer
- image URL if permitted
- candidate-to-ingredient mapping
- match confidence and reason

The retailer's API result is authoritative for availability and its own product details. Ask the user to decide when candidates are ambiguous or low-confidence.

## 8. PostgreSQL data model (initial logical model)

Start with only tables needed by the first vertical slice; evolve with Alembic migrations.

| Table | Key fields / purpose |
|---|---|
| `users` | Internal user ID, auth subject, created/updated timestamps |
| `user_preferences` | Dietary preferences, default servings, default retailer, address reference (avoid duplicating sensitive address data unless necessary) |
| `pantry_items` | User ID, canonical ingredient name, quantity, unit, updated timestamp |
| `recipes` | User ID, title, source URL, source type, servings, structured recipe payload, created timestamp |
| `shopping_sessions` | User ID, recipe ID, selected retailer, workflow state, delivery-location reference, timestamps |
| `session_ingredients` | Session ID, canonical ingredient, required/pantry/missing quantities, unit, optional flag |
| `product_matches` | Session ID, ingredient ID, retailer product ID, product snapshot, confidence, user selection |
| `retailer_connections` | User ID, retailer, provider connection subject, encrypted refresh/access token material only if allowed by retailer terms; token expiry/scopes. Never store password/OTP/payment details. |
| `approval_events` | Session ID, action, approved summary hash/version, user decision, timestamp |
| `orders` | Session ID, retailer, retailer order ID, status, safe summary, timestamps |
| `agent_runs` | Session ID, model/provider metadata, status, start/end time, correlation ID |
| `tool_invocations` | Agent run ID, tool name, safe input/output summary, status, duration, error code; redact secrets and personal data |

The retailer's cart remains authoritative; store only the snapshot/version and minimal references needed to reconcile the workflow. Do not store payment instruments.

## 9. API boundary (initial proposal)

Keep endpoints session-oriented and return explicit state. Exact routes can be finalised during implementation.

- `POST /api/v1/sessions` — start from a dish prompt or recipe URL.
- `GET /api/v1/sessions/{session_id}` — read current session and workflow state.
- `POST /api/v1/sessions/{session_id}/recipe/confirm` — confirm recipe/servings.
- `POST /api/v1/sessions/{session_id}/ingredients/confirm` — confirm ingredient list.
- `POST /api/v1/sessions/{session_id}/retailer` — select retailer and location reference.
- `POST /api/v1/sessions/{session_id}/products/search` — find candidates.
- `POST /api/v1/sessions/{session_id}/cart/approve` — approve the exact product selections to add.
- `GET /api/v1/sessions/{session_id}/cart` — read verified cart snapshot.
- `POST /api/v1/sessions/{session_id}/order/approve` — approve exact final order summary.
- `GET /api/v1/orders/{order_id}` — retrieve order status.

All user-specific routes require application authentication and ownership checks. Approval endpoints must bind to a specific cart version/summary, not a generic boolean flag.

## 10. Security, approvals and reliability

- Use delegated OAuth or the retailer's approved MCP authorisation flow. Never collect retailer passwords or OTPs.
- Store external tokens only if permitted, encrypted at rest, scoped to the minimum permissions and never logged.
- Use server-side session state; the extension stores only our app's short-lived auth/session data.
- Require user confirmation before a retailer cart mutation and separate fresh approval before checkout.
- Include the exact selected items, quantities, delivery address and payable total in the approval summary.
- Re-read the cart immediately before checkout. If the cart or amount changes, invalidate prior approval.
- Use an idempotency key if the retailer supports it. Persist request and order IDs. On timeout, query status before retrying.
- Apply request timeouts, bounded safe retries, maximum agent steps/tool calls and structured error handling.
- Rate-limit endpoints and tool use. Validate URLs to reduce SSRF risk when fetching recipe pages.
- Audit state transitions and approval decisions, but redact tokens, OTPs, payment and unnecessary address data.

## 11. Observability and evaluation

For each workflow, track:
- session ID and correlation ID;
- state transitions and elapsed time;
- tool name, safe arguments, result status and duration;
- model/provider and prompt/schema version;
- ingredient extraction accuracy and normalisation errors;
- product-match acceptance / correction rate;
- cart verification outcome;
- approval and checkout outcome.

Create offline test fixtures for recipe extraction, ingredient parsing, normalisation, pantry matching, product ranking and workflow transitions. Never use a real retailer order in automated tests.

## 12. Testing strategy

- Unit tests: ingredient parsing, unit conversion, serving scaling, pantry subtraction, state transitions, approval validation.
- Contract tests: Pydantic tool schemas, retailer adapter request/response fixtures, MCP error mapping.
- Integration tests: FastAPI + test PostgreSQL (or isolated test DB), mocked LLM and mocked retailer adapters.
- Extension tests: side panel input, page recipe extraction, API contracts and approval interactions.
- Safety tests: prove checkout is impossible before approval; prove stale approval is rejected after cart changes; prove timeout does not blindly re-submit an order.

## 13. Implementation sequence

Follow `IMPLEMENTATION_PLAN.md`. Build one thin vertical slice at a time. First get dish input → structured recipe → confirmed ingredients working with mock dependencies; only then add pantry, product search, cart and checkout stages.
