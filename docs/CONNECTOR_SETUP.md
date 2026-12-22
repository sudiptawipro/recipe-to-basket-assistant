# Retailer connector setup guide

This guide is for learning the official MCP onboarding paths. Swiggy Instamart now runs live on your own account: sign-in, search, cart update, payment choice and checkout, each behind its own approval. Zepto remains mock-only.

## What we have built

The backend has one internal retailer interface and fixture-backed mock implementations. The Swiggy Instamart adapter now uses the official MCP endpoint for OAuth, search, cart, payment options and checkout. Its tokens stay in backend process memory. Zepto still uses mock catalogue/cart/order. Product records contain retailer SKU/variation identifiers, brand, pack size and availability. The Chrome extension never holds retailer credentials.

Start the local API and extension using the README. Before retailer work, verify the recipe and pantry steps with the mock endpoints. No retailer OTP or payment information belongs in this project.

## Swiggy Instamart

Swiggy's official developer quickstart currently describes a self-serve local staging path. It uses OAuth 2.1 with PKCE and Dynamic Client Registration. The quickstart says production access requires a separate application and staging review. Start at the [Swiggy developer quickstart](https://mcp.swiggy.com/builders/docs/start/developer/), then read [OAuth authentication](https://mcp.swiggy.com/builders/docs/start/authenticate/) and the [Instamart tool reference](https://mcp.swiggy.com/builders/docs/reference/instamart/).

Learning sequence:

1. Read the current quickstart and its production access checklist.
2. Start the backend and select Swiggy Instamart in the extension. Click **Connect your Swiggy account**. The backend registers a public OAuth client dynamically and redirects to Swiggy.
3. Complete the OAuth consent in Swiggy's browser page. Enter any phone verification there; our app must never ask you to send us an OTP. The callback is `http://localhost:8000/api/v1/retailers/swiggy/callback`.
4. Return to the extension. To sign out later, press **Disconnect** beside the green Swiggy connected badge: the backend forgets the tokens at once and asks Swiggy to revoke them where Swiggy's OAuth metadata offers revocation.
4. Return to the extension and click **Refresh saved addresses**. Choose the address for the search, then search missing ingredients. The app calls the read-only `get_addresses` and `search_products` tools on `https://mcp.swiggy.com/im`.
5. Review live SKU/variant choices. From here on the side panel works on your real Swiggy cart and orders; see the next section.
6. Swiggy's current quickstart documents local development without prior production approval, and separate production access review for going live. Re-check its latest access and redirect URI requirements before sharing or deploying the app.

No client secret is expected in this guide: Swiggy's published direct developer flow says compatible clients use Dynamic Client Registration. Do not invent credentials or share a token with Codex. When we implement the adapter, we will decide the exact local callback URL and secure token handling first.

## Your first live Swiggy order

Every step below that changes something waits for your own click. A Swiggy order placed here is real and is charged like any other Swiggy order.

1. Empty or note your current Swiggy Instamart cart in the Swiggy app. The cart update replaces the whole cart.
2. In `backend`, run `alembic upgrade head` (this adds the payment column), start the backend, rebuild the extension (`npm run build`) and reload it in `chrome://extensions`.
3. Make a small recipe, select Swiggy Instamart, connect, refresh addresses and choose the address.
4. Search, pick one cheap product, press **Review selected products**. Check the warning about items it would replace.
5. Press **Update my Swiggy cart**. The panel shows the cart read back from Swiggy with its real bill and total. Open the Swiggy app and check it matches.
6. Choose **Cash on delivery** if Swiggy offers it; it is the simplest first test. Tick the approval and press **Place order on Swiggy** once.
7. For UPI, the panel opens Swiggy's own payment page. Pay there, and the panel checks the status by itself.
8. If the panel says the outcome is unknown, do not press again. Open **Orders** in the Swiggy app first. The app never resends a checkout.
9. To cancel, use Swiggy customer care in the Swiggy app. This project does not cancel orders.
10. To pay in the Swiggy app instead, choose **Finish in the Swiggy app** on the Order step and press **I'll finish in the Swiggy app**. Nothing is sent to checkout. Place the order in the Swiggy app, then press **Look for my order**, which only reads your Swiggy orders.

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
- Swiggy OAuth: tokens live only in backend process memory and are cleared on restart. Do not paste tokens into `.env`, extension files, source control, screenshots or logs. A later production-ready persistence design must use secure storage and comply with Swiggy terms.
- Zepto: no live retailer credential or token is configured. Its connector still needs an independently verified OAuth/client-registration flow before coding.
- Never commit `.env`. Check with `git status --short` before sharing a patch.

## What we will decide together before live calls

- Which environment and account to use for the first read-only search.
- The exact registered redirect URI and how its callback binds to a local user/session.
- Whether the project can retain refresh tokens under the retailer's current terms; otherwise, use a supported in-memory or OS-backed development store.
- Tool schemas, returned product IDs, error handling and data redaction.
- A test plan that uses fixtures and never places a real order.

Documentation checked on 2026-12-20. Retailer docs can change; re-check the linked official sources before connecting an account.
