# Retailer integration notes

## Scope

The user chooses either Swiggy Instamart or Zepto for a shopping session. We do not compare prices across retailers. The application uses one common retailer interface and separate retailer-specific adapters.

## Current implementation status

Swiggy Instamart now has an official OAuth 2.1 + PKCE sign-in path and live, read-only product search through its MCP server. The access and refresh tokens are held only in backend process memory; restart the local backend and sign in again. Saved addresses are fetched live for the UI; only the chosen address ID is stored with the shopping session, never the address text. Cart update and checkout remain disabled for Swiggy. Zepto catalogue, cart and checkout remain mock-only. No live order has been placed.

The official Swiggy Instamart reference lists `search_products`, `update_cart`, `get_cart`, `get_payment_options`, `checkout`, `check_payment_status`, and order tracking tools; the current live slice uses only `get_addresses` and `search_products`. User-facing variant selection uses the returned SKU and variation identifiers. `update_cart` replaces the complete desired grocery item list, so the live flow must show the current cart before approval and re-read it after mutation. Checkout must use payment methods returned by `get_payment_options`; the current app's Cash on Delivery and UPI choices are clearly simulated and never call Swiggy. See [CONNECTOR_SETUP.md](CONNECTOR_SETUP.md) for the learner walkthrough.

## Common adapter contract (conceptual)

```python
class RetailerAdapter(Protocol):
    async def get_serviceability(self, location: DeliveryLocation) -> Serviceability: ...
    async def search_products(self, query: str, location: DeliveryLocation) -> list[ProductCandidate]: ...
    async def add_to_cart(self, items: list[CartSelection], approval: CartApproval) -> CartMutationResult: ...
    async def get_cart(self) -> RetailerCart: ...
    async def checkout(self, approval: OrderApproval, cart_version: str) -> OrderResult: ...
    async def get_order_status(self, retailer_order_id: str) -> OrderStatus: ...
```

This is an internal domain interface, not a claim that each retailer exposes exactly these MCP tool names or identical capabilities. Each adapter maps the common operation to the currently documented retailer tools and schemas.

## Swiggy Instamart

- Treat the official Swiggy Builders Club / Instamart MCP documentation as the first place to verify supported tools and access requirements.
- The implemented callback is `http://localhost:8000/api/v1/retailers/swiggy/callback`; keep the backend running during the browser consent flow. OAuth data is in-memory for this local learning slice.
- Verify current application approval, credentials, OAuth flow, redirect URI registration, scopes, rate limits, and terms before enabling a live adapter.
- Confirm whether product search, serviceability, cart mutation, checkout and order tracking are available to this specific integration/client.
- Begin with local/mock development. Do not assume local developer access is the same as production approval.

Reference starting points (re-check current versions before coding):
- https://mcp.swiggy.com/builders/docs/reference/instamart/
- https://mcp.swiggy.com/builders/

## Zepto

- Use the official Zepto MCP repository/documentation as a starting point, then verify current state and terms.
- Confirm whether an independently developed Chrome extension/backend can register the required OAuth redirect URI and obtain production access.
- Confirm whether the documented tools perform real cart changes/orders or provide a sandbox; never test using a real user order without explicit approval.
- Do not assume a public repository means unrestricted production access or permission for commercial usage.

Reference starting point (re-check current versions before coding):
- https://github.com/zeptonow/mcp

## Integration checklist

Before a live integration is merged, document:

- [ ] Official documentation URL and date checked.
- [ ] App registration / production approval status.
- [ ] OAuth flow, redirect URI and token refresh details.
- [ ] Required scopes and least-privilege rationale.
- [ ] Tool names, input/output schemas and error codes.
- [ ] Serviceability and location handling.
- [ ] Cart update and cart read-back behavior.
- [ ] Checkout approval semantics and payment handoff behavior.
- [ ] Order status retrieval and timeout recovery.
- [ ] Rate limits, terms, data retention and permitted use.
- [ ] Mock contract tests and failure-mode tests.

## Safety rules

No private API scraping, reverse-engineered endpoints, login automation or password/OTP capture. Keep retailer credentials out of the extension. Do not log tokens. Treat add-to-cart as a side effect requiring explicit confirmation. Treat checkout as a separate side effect requiring fresh approval for the exact final cart, address and payable amount.
