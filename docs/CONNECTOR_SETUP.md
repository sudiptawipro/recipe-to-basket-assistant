# Retailer connector setup guide

This guide is for learning the official MCP onboarding paths. The current complete local journey uses mock adapters; it does not connect to Swiggy or Zepto and cannot change a real cart or place an order. We will add live adapters only after their OAuth paths and permissions are verified.

## What we have built

The backend has one internal retailer interface and two fixture-backed implementations. A shopping session selects one retailer, searches that retailer's mock catalogue, previews and confirms exact pack choices, verifies a mock cart, then exercises separate mock order approval and status. Product records contain a retailer product ID, brand, pack size, availability, confidence and a match reason. The Chrome extension never holds retailer credentials.

Start the local API and extension using the README. Before retailer work, verify the recipe and pantry steps with the mock endpoints. No retailer OTP or payment information belongs in this project.

## Swiggy Instamart

Swiggy's official developer quickstart currently describes a self-serve local staging path. It uses OAuth 2.1 with PKCE and Dynamic Client Registration. The quickstart says production access requires a separate application and staging review. Start at the [Swiggy developer quickstart](https://mcp.swiggy.com/builders/docs/start/developer/), then read [OAuth authentication](https://mcp.swiggy.com/builders/docs/start/authenticate/) and the [Instamart tool reference](https://mcp.swiggy.com/builders/docs/reference/instamart/).

Learning sequence:

1. Read the current quickstart and its production access checklist.
2. Use the official staging path with a compatible MCP client. The documented Instamart server is `https://mcp.swiggy.com/im`.
3. Complete the OAuth consent in Swiggy's browser page. Enter any phone verification there; our app must never ask you to send us an OTP.
4. Start with the read-only `search_products` tool. It returns product variants and their SKU-level identifiers; the docs say to search first and ask the user which variant they want.
5. Do not try cart or checkout calls from a learning session. Swiggy documents `update_cart`, `get_cart`, and `checkout` separately; we'll first implement and test approval gates using mocks.
6. Once the local integration is ready, apply for production access using Swiggy's form. Its current checklist asks for integration and organization details, exact redirect URIs, requested server scopes, expected use/volume and a demo.

No client secret is expected in this guide: Swiggy's published direct developer flow says compatible clients use Dynamic Client Registration. Do not invent credentials or share a token with Codex. When we implement the adapter, we will decide the exact local callback URL and secure token handling first.

## Zepto

Zepto's [official MCP repository](https://github.com/zeptonow/mcp) documents `https://mcp.zepto.co.in/mcp`, OAuth sign-in, and product search, cart and order tools. It says this is a real account integration, not a sandbox, and orders are real. The published allowlist includes `http://127.0.0.1` and `http://127.0.0.1/callback` for local clients.

Learning sequence:

1. Read the repository's current README and confirm its account and client requirements.
2. Connect to the documented server only through an MCP client that owns the OAuth callback flow.
3. Complete phone verification in Zepto's official browser flow. Never paste the OTP into this project or a chat.
4. Limit the first exercise to catalogue search and inspect the returned product/variant identifiers.
5. Treat every cart and order tool as live. Do not invoke them during connector setup.

The public repository does not establish that every independent application has production or commercial permission. Before a live backend adapter is enabled, we will verify the current terms and OAuth client-registration path for this project.

## Where credentials go

- Gemini: the user-provided `GEMINI_API_KEY` goes in the ignored repository-root `.env`; it is read only by the backend.
- Retailers: no retailer credential or token is configured in this Stage 0–4 mock implementation. When a live adapter is approved, its OAuth callback and server-side token storage will be designed first. Never put a retailer token in extension files, `extension/`, source control, screenshots or logs.
- Never commit `.env`. Check with `git status --short` before sharing a patch.

## What we will decide together before live calls

- Which environment and account to use for the first read-only search.
- The exact registered redirect URI and how its callback binds to a local user/session.
- Whether the project can retain refresh tokens under the retailer's current terms; otherwise, use a supported in-memory or OS-backed development store.
- Tool schemas, returned product IDs, error handling and data redaction.
- A test plan that uses fixtures and never places a real order.

Documentation checked on 2026-12-20. Retailer docs can change; re-check the linked official sources before connecting an account.
