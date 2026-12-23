# Architecture decisions

This document records decisions so product intent does not get lost during implementation.

| ID | Decision | Rationale | Status |
|---|---|---|---|
| D-001 | Product is a Recipe-to-Basket Assistant, not a recipe saver. | Core value is converting cooking intent into a retailer basket. | Accepted |
| D-002 | Dish-first is the primary entry point; recipe URL clipping is secondary. | A single intent-driven experience supports both recipe discovery and clipping. | Accepted |
| D-003 | Support one retailer per shopping session. | Keeps the first version focused and avoids multi-retailer orchestration. | Accepted |
| D-004 | Swiggy Instamart is the first integration target; Zepto follows behind the same adapter contract. | Build one integration path first while retaining a clean extension point. | Proposed / validate access |
| D-005 | No cross-retailer price comparison. | Explicitly excluded from product scope. | Accepted |
| D-006 | PostgreSQL is the primary application database, hosted on Supabase initially. | Relational data fits users, pantry, recipes, sessions, approvals and order references. | Accepted |
| D-007 | Use FastAPI, Pydantic, SQLAlchemy 2 and Alembic. | Typed Python API and maintainable relational persistence. | Accepted |
| D-008 | Build an application-owned agent harness and bounded state machine first. | Makes the learning objectives visible and avoids unnecessary orchestration dependencies. | Accepted |
| D-009 | Put LLM providers behind an adapter. | Avoids provider lock-in and enables mocked model tests. | Accepted |
| D-010 | Use MCP client adapters for retailer integrations where official access is authorised. | Provides a standard integration boundary without coupling domain logic to retailer schemas. | Proposed / validate current docs |
| D-011 | Ask for confirmation before cart mutation and separate fresh approval before checkout. | Cart changes affect an external account; ordering is a consequential financial action. | Accepted |
| D-012 | Do not scrape logged-in retailer pages or store retailer passwords/OTP/payment data. | Security, privacy and reliability. | Accepted |
| D-013 | The pantry keeps names of usual staples only; each recipe asks what you have today, and only those answers are subtracted (stored on the session). Indian kitchen basics (salt, sugar, cooking oil, common spices) start marked Have enough in that check and can be switched off. | A pantry changes daily, so saved quantities go stale and would silently drop items from the basket. | Accepted (Dec 22) |
| D-014 | On the Order step you choose: pay here (the payment methods Swiggy returns, as before) or finish in the Swiggy app. The app path sends no checkout: the verified cart is already in your Swiggy account, so the app notes your open orders, and a read-only `get_orders` lookup later finds the new one and moves CART_VERIFIED to AWAITING_APP_ORDER (waiting for you in the Swiggy app), and the lookup ends it as ORDER_CONFIRMED. Paying here or going back after a hand-off first looks for that order and stops if it exists. | Swiggy's MCP has no 'open in app' tool, and many people prefer paying in the Swiggy app they trust. A hand-off must never lead to paying twice. | Accepted (Dec 22) |
| D-015 | A recipe from a page is scaled to the Servings you asked for, by your servings over the page's own recipeYield, through the scale_recipe tool before you confirm it. A page with no yield keeps its quantities as written and the panel says so. Scaled quantities keep two decimals at most. | Simple and visible: one line such as "The recipe serves 4; quantities scaled to 2", and you can still edit any row. Guessing a yield would quietly change every amount. | Accepted (Dec 22) |
| D-016 | While finding products the agent chooses among four read-only tools: get_pantry (new), calculate_missing_ingredients, scale_recipe and retailer_search_products, each with a one-line description. It sends no records itself: the harness fills in the session's recipe and pantry. Write tools (cart, checkout) are never on its list, and the loop may take 6 steps inside a 12-call budget. A read that times out or loses its connection is tried once more by the harness; a write never is, it is looked up instead. A tool that still fails is reported to the model as a result. | Makes the agent really choose its next tool, so Under the hood shows decide, check, do and retry in one run, while approvals and writes stay in fixed code. | Accepted (Dec 22) |
| D-017 | The agent also gets calculate_basket_cost: it names products from its search, and code works out whole packs, line costs and the total. Each query repeats the agent's earlier reasons, calls and results. A refusal says which argument is wrong and what to use instead. The loop may take 8 steps, still inside 12 calls. Every full LLM conversation is saved as a Markdown file in `llm-logs/`, with emails, phone numbers and keys removed; `LLM_LOG_DIR=` turns it off. | The model should not do sums, and it corrects itself better when told exactly what was wrong. The saved conversation shows what the agent was asked and did; the event table stays short and masked. | Accepted (Dec 23) |
| D-018 | When the AI service fails on its side (a server error, a timeout or a lost connection), the agent loop asks the same question again: after 3 seconds, and if that fails, after 8 more. A second timeout gets no third try, because the person has already waited a minute. Extra tries are not new steps. If they all fail, fixed code finishes the search, as before. A bad key or a bad request is not tried again. | A short outage at Google should not end the agent's work, and asking again changes nothing outside the app. | Proposed (Dec 23) |

## Open decisions to resolve during implementation

1. Which LLM provider/model to use first (keep it configurable regardless).
2. Authentication approach for our own application and Chrome extension.
3. Exact recipe extraction fallback and URL-fetching protections.
4. Current Swiggy Instamart and Zepto production access requirements, OAuth registration and permitted use.
5. Whether retailer cart mutation and checkout APIs support idempotency keys or version checks.
6. Whether to use Supabase Auth or a separate application auth provider.

Do not quietly change an accepted decision. Update this file and explain the trade-off in the implementation PR/commit.
