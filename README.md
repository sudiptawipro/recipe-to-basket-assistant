# Recipe-to-Basket Assistant

Turn a dish idea or an online recipe into a ready-to-review quick-commerce basket.

A user describes a dish (for example, “chicken Thai green curry for four”) or clips a recipe page. The assistant extracts or creates the recipe, standardises its ingredients, checks the user's pantry, searches one selected quick-commerce retailer (Swiggy Instamart or Zepto), and prepares a retailer cart. The user reviews the final cart and explicitly approves before any order is placed.

This is also a practical learning project for building an **agentic application with a controlled agent harness**. Each product feature teaches a concept: structured LLM output, tools, state, MCP, workflow orchestration, verification, and human approval.

## Start here

1. **[Product brief](docs/PRODUCT_BRIEF.md)** — what we are building, for whom, and what is in/out of scope.
2. **[User journey (visual HTML)](docs/USER_JOURNEY.html)** — each user action mapped to implementation and the agentic AI concept we learn.
3. **[Technical design](docs/TECHNICAL_DESIGN.md)** — the system design Codex should follow: components, agent harness, tool contracts, MCP, database model, workflow and safety.
4. **[Implementation plan](docs/IMPLEMENTATION_PLAN.md)** — staged build plan with acceptance criteria.
5. **[Architecture decisions](docs/DECISIONS.md)** — agreed choices and open questions.
6. **[Retailer integration notes](docs/RETAILER_INTEGRATION_NOTES.md)** — integration assumptions and validation checklist.
7. **[Codex instructions](AGENTS.md)** — repository-specific rules for coding agents.

## Product direction

**Primary journey:** dish idea / recipe URL → recipe → confirmed ingredients → pantry check → select one retailer → product matches → confirm cart update → retailer cart → explicit order approval → checkout.

**Retailers:** Swiggy Instamart first, Zepto through the same adapter interface. The user chooses one retailer per shopping session. There is no cross-retailer price comparison in this project.

## Proposed stack

- Chrome Extension: Manifest V3 + TypeScript.
- Backend: Python + FastAPI + Pydantic.
- Agent harness: application-owned bounded workflow, typed tool registry, validation, state management and approval gates.
- Database: PostgreSQL (Supabase-hosted initially), SQLAlchemy 2 and Alembic.
- Retailer connectivity: MCP client adapters for retailer integrations that are officially available and approved for our use.
- Tests: pytest for backend tools/workflows; extension tests for UI and browser message contracts.

The LLM provider must sit behind an adapter so the application is not coupled to one model vendor. Use the model for interpretation and ambiguity resolution; use deterministic code for quantities, unit conversion, state transitions and safety checks.

## Current status

This repository starts with product and technical design documents only. There is no production retailer credential, OAuth registration, retailer access approval, or live ordering capability assumed. Validate current official documentation, permissions and terms before implementing live integrations.

## Local setup

The implementation plan starts with backend contracts and mock tools, then adds the Chrome extension and retailer adapters. Do not commit secrets. Copy `.env.example` to `.env` locally when implementation begins; `.env` is ignored by Git.

## Non-negotiable safety rules

- Never ask for or store retailer passwords, OTPs or payment credentials.
- Do not scrape authenticated retailer pages or automate private logged-in browser sessions.
- Show the selected products and obtain user confirmation before changing the retailer cart.
- Checkout/order placement is a separate action. Re-read the cart, show the exact delivery address and payable total, and require explicit user approval.
- If checkout times out, query order status before retrying. Never blindly retry a potentially successful order.
- Treat retailer catalogue, stock, cart totals, payment and order status as retailer-owned truth.
