# Instructions for Codex and coding agents

## First read

Before changing code, read `README.md`, `docs/PRODUCT_BRIEF.md`, `docs/USER_JOURNEY.html`, `docs/TECHNICAL_DESIGN.md`, `docs/IMPLEMENTATION_PLAN.md`, `docs/DECISIONS.md`, and `docs/RETAILER_INTEGRATION_NOTES.md`.

## Product intent

Build a Chrome extension that converts a dish idea or recipe URL into a quick-commerce shopping basket. The main path is dish-first. Recipe clipping is the second entry point. Support one selected retailer per session: Swiggy Instamart first, Zepto second. Do not build cross-retailer price comparison.

## Architecture rules

1. Keep the Chrome extension thin. Business logic, secrets, agent orchestration and retailer MCP connections belong in the backend.
2. Keep model-provider code behind an adapter. Do not let provider-specific response objects leak into domain logic.
3. Build a small, explicit agent harness. Prefer a deterministic state machine and typed tools over a multi-agent framework. Do not add LangGraph, CrewAI or another orchestration framework without a documented reason and approval.
4. The LLM may interpret user intent, extract recipe content and rank ambiguous product candidates. Use deterministic Python code for calculations, unit conversion, pantry arithmetic, state transitions, policy checks and idempotency.
5. Every tool must have a typed input/output contract, validation, clear error semantics and tests. No arbitrary Python execution, dynamic SQL, or unrestricted database access from the model.
6. The agent may invoke only tools allowlisted for the current workflow state. Enforce tool permissions in backend code, not only in prompts.
7. Use PostgreSQL as the persistent source of truth. Access it through repository/service functions and narrowly scoped tools.
8. Implement retailer integrations behind a common adapter interface. Keep retailer-specific MCP protocol details and schemas inside each adapter.
9. Use official, authorised retailer integrations only. Do not scrape retailer sites, reverse-engineer private APIs, capture OTPs, or automate authenticated pages.
10. No retailer password, OTP, card data or payment credentials in our database, logs, browser storage or prompts.

## Approval and side-effect rules

- Read-only operations (recipe extraction, pantry read, catalogue search) may run within the user's request.
- Before mutating the retailer cart, display exact product choices and quantities and obtain the user's confirmation.
- Cart mutation permission is not checkout permission.
- Before checkout, re-read the retailer cart and obtain fresh explicit approval for the exact address and payable amount.
- If the cart, amount, delivery address or payment selection materially changes, invalidate the previous approval and request approval again.
- On a checkout timeout or ambiguous response, query order status/history before any retry. Do not blindly repeat a non-idempotent order call.

## Engineering workflow

- Implement one vertical slice at a time, following `docs/IMPLEMENTATION_PLAN.md`.
- Do not scaffold all planned features in one large change. Keep every stage runnable and tested.
- Write or update tests with each feature. Add contract tests around retailer adapters using fixtures/mocks; tests must never place real orders.
- Keep configuration explicit and validate it at startup. Never commit `.env` files or credentials.
- Add database changes through Alembic migrations; do not mutate production schemas manually.
- Keep API request/response models in Pydantic. Use clear domain models for recipes, ingredients, pantry items, product candidates, carts and workflow state.
- Log correlation IDs, tool names, durations and safe outcome metadata. Redact tokens, personal address details, OTPs and payment data.
- Add bounded retries only for safe transient operations. Use timeouts and maximum tool-call / workflow limits.
- Avoid unnecessary abstractions, speculative features and dependencies. Explain any significant deviation from the design documents before implementing it.

## Definition of done

A feature is done only when its acceptance criteria are met, tests pass, failure paths are considered, documentation is updated, and no secret or real customer credential is present in the diff.
