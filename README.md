# Recipe-to-Basket Assistant

Turn a dish idea or an online recipe into a ready-to-review quick-commerce basket.

A user describes a dish (for example, “chicken Thai green curry for four”) or clips a recipe page. The assistant extracts or creates the recipe, standardises its ingredients, checks the user's pantry, searches one selected quick-commerce retailer (Swiggy Instamart or Zepto), and prepares a retailer cart. The user reviews the final cart and explicitly approves before any order is placed.

This is also a practical learning project for building an **agentic application with a controlled agent harness**. Each product feature teaches a concept: structured LLM output, tools, state, MCP, workflow orchestration, verification, and human approval.

## The agent and its tools

When you press **Find products**, the AI model works in a loop. Each query carries the goal and everything so far: its earlier reasons, tool calls and results. It replies with one tool call, the backend checks and runs it, and the result goes into the next query, until the model calls `finish`. It gets at most 8 steps.

The model can choose these five tools. All of them only read:

| Tool | What it does | Why the model needs it |
|---|---|---|
| `get_pantry` | Reads what you keep at home and what you have for this recipe | It cannot know your kitchen |
| `calculate_missing_ingredients` | Subtracts what you have from the recipe | Exact unit maths |
| `scale_recipe` | Shows the amounts for another number of servings | Exact maths |
| `retailer_search_products` | Finds products, packs, prices and stock in the shop | It would invent live prices |
| `calculate_basket_cost` | Works out whole packs, line costs and the total | Exact maths |

Changing the cart and placing an order are never offered to the model. They run only after you approve them.

**See the reasoning:** press **Under the hood** in the side panel header.

**LLM logs:** every full conversation (query, LLM response, tool call, result) is saved in `llm-logs/`, one file per basket. Each file starts its product search with the tools the agent asked for, in order. Emails, phone numbers and keys are removed, but read a file before you commit it: it lists your recipe and pantry items.

### Tools used in each example

These are real runs on Swiggy Instamart with Gemini, copied to `llm-logs/examples/` unedited.

| Example | Tools the agent used, in order | What it did | Log |
|---|---|---|---|
| Easy chicken curry for 2, most items already at home | `get_pantry`, `calculate_missing_ingredients`, `retailer_search_products`, `calculate_basket_cost`, then `finish` | Found that only chicken and yogurt were needed, compared the products and suggested one pack of each, Rs 302 in total | [Full conversation](llm-logs/examples/1-easy-chicken-curry.md) |
| Methi paratha for 2, everything but the flour at home | `get_pantry`, `calculate_missing_ingredients`, `retailer_search_products`, `calculate_basket_cost`, then `finish` | Found that only 200 g of flour was needed, compared five packs of atta and suggested the cheapest, 1 kg for Rs 72 | [Full conversation](llm-logs/examples/2-methi-paratha.md) |
| Chicken Thai green curry for 4, nothing at home | `get_pantry`, `calculate_missing_ingredients`, `retailer_search_products` three times, `calculate_basket_cost`, then `finish` | Searched for all 12 ingredients, then searched twice more with other words for the six it couldn't buy. It still found nothing suitable in stock for those, so it suggested products for the other six, Rs 1,066 in total | [Full conversation](llm-logs/examples/3-chicken-thai-green-curry.md) |

## How it works

**[docs/explainer.html](docs/explainer.html)** is the current explainer, for readers who are not technical. Overview shows every part, and clicking one opens its details. System design follows one order through the whole system in 16 steps. GitHub shows HTML files as code, so download the file or clone the repository and open it in a browser.

## Start here

1. **[Product brief](docs/PRODUCT_BRIEF.md)** — what we are building, for whom, and what is in/out of scope.
2. **[User journey (visual HTML)](docs/USER_JOURNEY.html)** — each user action mapped to implementation and the agentic AI concept we learn. An earlier, more technical deck with code on each step is [docs/demo/explainer.html](docs/demo/explainer.html); the current explainer is [docs/explainer.html](docs/explainer.html).
3. **[Technical design](docs/TECHNICAL_DESIGN.md)** — the system design Codex should follow: components, agent harness, tool contracts, MCP, database model, workflow and safety.
4. **[Implementation plan](docs/IMPLEMENTATION_PLAN.md)** — staged build plan with acceptance criteria.
5. **[Architecture decisions](docs/DECISIONS.md)** — agreed choices and open questions.
6. **[Retailer integration notes](docs/RETAILER_INTEGRATION_NOTES.md)** — integration assumptions and validation checklist.
7. **[Retailer connector setup guide](docs/CONNECTOR_SETUP.md)** — official Swiggy/Zepto onboarding pointers and safe learning sequence.
8. **[Learn-by-building guide](docs/LEARNING_GUIDE.md)** — what each stage teaches, how to demo it, and how to explain the design.
9. **[Codex instructions](AGENTS.md)** — repository-specific rules for coding agents.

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

The local app implements the full dish-to-order journey. With Swiggy Instamart it runs live, on your own account: sign-in, address and product search, cart update, payment choice and checkout, each behind its own approval and through the audited agent harness. Zepto remains mock-only. A Swiggy order placed from the side panel is real: see [your first live Swiggy order](docs/CONNECTOR_SETUP.md#your-first-live-swiggy-order) before trying it.

## Local setup

Current layout:

```text
backend/       FastAPI application and Python project configuration
extension/     Chrome Manifest V3 side panel and TypeScript service worker
docs/          Product, architecture and implementation documentation
```

The backend targets Python 3.11 or newer. From the repository root:

```bash
cp -n .env.example .env
docker compose up -d db
cd backend
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
alembic upgrade head
python -m recipe_to_basket
```

The health endpoint is `http://127.0.0.1:8000/health`. Backend checks use:

```bash
ruff check src tests
ruff format --check src tests
pytest
```

Most API tests use in-memory SQLite. To also run the whole flow against the Compose Postgres database (after `alembic upgrade head`), set `TEST_DATABASE_URL`; the test removes the rows it writes:

```bash
TEST_DATABASE_URL=postgresql+psycopg://postgres:postgres@127.0.0.1:5432/recipe_to_basket pytest
```

If `docker compose up -d db` fails because port 5432 is taken, another Postgres (for example Postgres.app or Homebrew) is already running on your Mac. Stop it, or use that server and point `DATABASE_URL` at it.

Set `GEMINI_API_KEY` in the repository root `.env` to enable dish-to-recipe generation and recipe-page fallback extraction. The extension never receives this key. A recipe page with valid Recipe JSON-LD can be extracted without calling Gemini.

The Compose database is for local development only and binds to `127.0.0.1`. Its sample database password is public and must never be reused outside local development.

If you do not have Docker installed yet, you can run the learning UI against a local SQLite file. In the root `.env`, set:

```dotenv
DATABASE_URL=sqlite:///./recipe_to_basket.sqlite3
```

Then run `alembic upgrade head` and `python -m recipe_to_basket` from `backend/` as above. This is a local demo shortcut; PostgreSQL remains the app's intended persistent database and the default configuration.

The extension targets Chrome with Manifest V3. From the repository root:

```bash
cd extension
npm install
npm run build
```

In Chrome, open `chrome://extensions`, enable Developer mode, choose **Load unpacked**, and select the `extension/` directory. Click the extension toolbar icon to open the side panel. Rebuild after changing TypeScript files. `extension/dist/` is generated and ignored by Git.

Press **Under the hood** in the side panel header to open the live internals view in a full tab. It follows the newest session by itself: each step you take in the side panel appears as a run, with its state changes, tool calls, the agent loop's model calls and tool requests, refusals and approvals, laid out in lanes (you, API, harness, model, shop). Click any event for its masked details. **Replay** plays a finished session again, which is handy for a recording. Set `AGENT_MODE=fixed` in `.env` to show the deterministic pipeline instead of the agent loop.

`.env` is local only and ignored by Git. `GEMINI_API_KEY` is read by the backend's Gemini adapter. Put your key in your local `.env`; leave it blank in `.env.example`. The extension must never receive this key.

## Non-negotiable safety rules

- Never ask for or store retailer passwords, OTPs or payment credentials.
- Do not scrape authenticated retailer pages or automate private logged-in browser sessions.
- Show the selected products and obtain user confirmation before changing the retailer cart.
- Checkout/order placement is a separate action. Re-read the cart, show the exact delivery address and payable total, and require explicit user approval.
- If checkout times out, query order status before retrying. Never blindly retry a potentially successful order.
- Treat retailer catalogue, stock, cart totals, payment and order status as retailer-owned truth.
