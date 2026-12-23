# Learn by building

Use this guide to explain each vertical slice to a teammate or teacher. The goal is to be able to point at working code, show a test, and explain why the boundary exists.

## Stage 0 — Project shell

**Learn:** How a thin Chrome extension talks to a Python API; where local settings live; how a TypeScript build becomes extension files.

**Show:** Run the API and open `/health`; build `extension/`; inspect `manifest.json` and see that its service worker only opens the side panel.

**Explain:** “The extension is a small user interface. The backend owns application logic and secrets. `.env` is local and ignored by Git.”

## Stage 1 — Recipe input and review

**Learn:** Structured model output, Pydantic validation, provider adapters, HTML structured data and a browser-to-backend API call.

**Show:** Paste a dish into the side panel, inspect the validated session response, edit a recipe ingredient, and confirm it. Then parse the JSON-LD fixture test without calling a model.

**Explain:** “The LLM helps interpret or generate a recipe. The domain receives our `Recipe` type, not a Gemini response object. JSON-LD is preferred because it is explicit page data; model fallback is bounded and validated.”

**Discuss:** Why we fetch only public HTTP(S) pages, reject redirects, cap the response size and avoid converting arbitrary HTML into instructions for backend tools.

## Stage 2 — Quantities and pantry

**Learn:** Decimal arithmetic, unit dimensions, transparent pantry subtraction, SQLAlchemy repositories and Alembic migrations.

**Show:** Scale a recipe from two to three servings; show that kilograms convert to grams but kilograms do not convert to millilitres; add pantry stock and inspect the missing quantity.

**Explain:** “Math stays deterministic. If a unit cannot be compared safely, the result is marked uncertain instead of silently dropping the ingredient.”

**Discuss:** Why schema changes are migrations, and why tests use SQLite fixtures while the application is designed for PostgreSQL.

## Stage 3 — Workflow and tool safety

**Learn:** Explicit state machines, typed tool contracts, permission checks, bounded execution, timeouts and redacted audit metadata.

**Show:** Try an allowed recipe tool in `RECIPE_READY`, then try the same tool or a pantry tool in the wrong state and see it rejected. Trigger the call limit and timeout tests. Inspect an audit event and confirm it stores the tool name and result status, not the input payload.

**Explain:** “A model may suggest a tool, but backend code checks the state and validates the typed input and output. The model cannot invent a retailer tool or jump the workflow to checkout.”

## Stage 4 — Retailer search

**Learn:** Adapter pattern, stable internal product candidates, one-retailer-per-session, and why a mock is useful before a live connector.

**Show:** Run pantry check, select one retailer, search missing ingredients, inspect product variants and try to change the retailer. The API rejects the change.

**Explain:** “Both mocks implement the same `RetailerAdapter`. Retailer IDs and schemas stay behind that boundary. Search is read-only; a product result is a candidate, not a user decision.”

**Discuss:** The fixture tests teach the contract without authenticating a real account or touching a cart. Compare the internal `ProductCandidate` to the retailer’s raw fields when implementing an adapter.

## Stage 5 — Cart approval

**Learn:** Distinguishing a proposed cart from an external side effect, exact product/quantity approval, idempotency and read-back verification.

**Show:** In the extension, choose exact product variants and pack counts, preview the exact cart, approve the update and read the mock cart back.

**Explain:** “A product search result is only a candidate. Cart mutation is a separate step and requires the reviewed item IDs and quantities.”

## Stage 6 — Checkout approval

**Learn:** Fresh approval for a specific cart version, address and amount; recovery from ambiguous timeouts; why checkout must be a separate tool permission.

**Show:** The extension displays the exact mock amount and delivery address before its separate order approval. A stale amount is rejected and repeating the same approved mock request returns the same order ID.

**Explain:** “Checkout approval is tied to the cart version, amount and address. Cart approval does not approve checkout.” The mock order reports `PLACED`; it does not represent a real delivery.

## Retailer connector learning path

See [CONNECTOR_SETUP.md](CONNECTOR_SETUP.md) for the current official Swiggy/Zepto onboarding steps. Start with a read-only staging/search exercise. A successful search is enough to learn MCP discovery, OAuth and response mapping; it does not require a real cart or order.

## A short presentation structure

1. State the user problem and the user control points.
2. Trace one request from side panel to API to a typed domain object.
3. Show one deterministic calculation and its test.
4. Show one invalid workflow/tool call being rejected.
5. Explain what is mocked, what is live, and why a real retailer order is never a test fixture.

## Video walkthrough outline

Use this as a recording plan when the full extension journey is ready. The first minute introduces the product; the rest follows the user's journey and ties each screen to the code and lesson.

| Segment | On screen | Explain |
|---|---|---|
| Product promise | Title card, then side panel | “Turn a dish idea or recipe page into a basket ready for your review.” State that the user chooses one retailer and controls every external action. |
| Explainer (current) | [docs/explainer.html](explainer.html), three key pages and ten chapters | Tell the story to people who are not technical: the parts, the system design and one order through all of it, then each part in detail. |
| Journey map (earlier, technical) | [docs/demo/explainer.html](demo/explainer.html), one step per screen | Walk the 12 steps from dish to audit trail: what the user sees, what the backend does, the agentic idea, and the code. Then the takeaways and limits slides. |
| Capture and recipe | Enter a dish or URL in the extension; open the response in API docs/code | Show extension-to-API messaging, JSON-LD extraction and the Gemini adapter. Teach structured output and provider isolation. |
| Review and quantities | Edit an ingredient/serving count; show scaling test | Explain Pydantic validation and why quantity arithmetic is deterministic. |
| Pantry | Add stock, run missing-ingredient calculation | Explain compatible units, Decimal arithmetic and visible uncertainty. Show the migration and repository boundary. |
| Workflow safety | Show a valid and rejected tool/state call | Explain state machines, typed tools, allowlists, timeouts and redacted audit events. |
| Product discovery | Choose mock retailer; compare returned pack sizes | Explain the adapter pattern and why the current catalogue is a fixture. Clearly label this as mock search. |
| Cart and checkout | Show exact approval screens in the local mock journey; for a later production recording, use only an authorized live connector | Show cart approval and separate fresh order approval. Clearly label whether the retailer connection is mock, staging or live. |
| Live demo | Start at the side panel and complete the longest verified path | Let the workflow run without switching to slides. Finish by showing the test command and one safety test. |
| Closing | Repository and next step | Summarise what was learned and name the remaining authorized retailer setup work. |

Before recording, run the documented build and checks, restart the API, use a fresh test database/session, and verify the exact demo path. Keep `.env`, API keys, browser notifications and personal account data out of the recording. The current delivery status is mock-only. Do not imply that it is a live order or delivery.
