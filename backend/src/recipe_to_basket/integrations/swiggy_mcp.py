"""Swiggy Instamart MCP client for approved cart operations and discovery.

OAuth tokens stay in process memory and never enter the database, extension, or logs.
Cart updates replace the full item list and must be followed by a cart read-back.
"""

import base64
import hashlib
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx

BASE_URL = "https://mcp.swiggy.com"
SERVER_URL = f"{BASE_URL}/im"
CALLBACK_URL = "http://localhost:8000/api/v1/retailers/swiggy/callback"


class SwiggyError(RuntimeError):
    """Safe, user-displayable failure from the official Swiggy MCP service."""


@dataclass
class OAuthAttempt:
    state: str
    verifier: str
    client_id: str


@dataclass
class OAuthTokens:
    access_token: str
    refresh_token: str
    expires_at: float
    client_id: str


class SwiggyMCP:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._attempt: OAuthAttempt | None = None
        self._tokens: OAuthTokens | None = None
        self._transport = transport  # tests inject a fake Swiggy server here

    def _client(self, timeout: float) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=timeout, transport=self._transport)

    @property
    def connected(self) -> bool:
        return self._tokens is not None

    async def begin_authorization(self) -> str:
        verifier = secrets.token_urlsafe(48)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )
        state = secrets.token_urlsafe(32)
        async with self._client(15.0) as client:
            response = await client.post(
                f"{BASE_URL}/auth/register",
                json={
                    "client_name": "Recipe-to-Basket Assistant (local)",
                    "redirect_uris": [CALLBACK_URL],
                    "grant_types": ["authorization_code", "refresh_token"],
                    "response_types": ["code"],
                    "token_endpoint_auth_method": "none",
                },
            )
            response.raise_for_status()
            client_id = response.json().get("client_id")
        if not isinstance(client_id, str) or not client_id:
            raise SwiggyError("Swiggy did not return an OAuth client ID")
        self._attempt = OAuthAttempt(state=state, verifier=verifier, client_id=client_id)
        query = urlencode(
            {
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": CALLBACK_URL,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": state,
                "scope": "mcp:tools",
            }
        )
        return f"{BASE_URL}/auth/authorize?{query}"

    async def finish_authorization(self, code: str, state: str) -> None:
        attempt = self._attempt
        if attempt is None or not secrets.compare_digest(state, attempt.state):
            self._attempt = None
            raise SwiggyError("Swiggy sign-in could not be verified. Start connect again.")
        self._attempt = None
        async with self._client(15.0) as client:
            response = await client.post(
                f"{BASE_URL}/auth/token",
                json={
                    "grant_type": "authorization_code",
                    "code": code,
                    "code_verifier": attempt.verifier,
                    "redirect_uri": CALLBACK_URL,
                    "client_id": attempt.client_id,
                },
            )
            response.raise_for_status()
            token = response.json()
        self._tokens = OAuthTokens(
            access_token=token["access_token"],
            refresh_token=token["refresh_token"],
            expires_at=time.time() + int(token.get("expires_in", 432000)),
            client_id=attempt.client_id,
        )

    async def disconnect(self) -> bool:
        """Sign out: forget the tokens now, and ask Swiggy to revoke them where it offers that.

        The tokens are dropped first, whatever happens next, so nothing here can keep the
        account connected. Revocation is best effort (RFC 7009), and only when Swiggy's own
        OAuth metadata names a revocation endpoint. Returns whether Swiggy confirmed it.
        """
        tokens, self._tokens, self._attempt = self._tokens, None, None
        if tokens is None:
            return False
        try:
            async with self._client(10.0) as client:
                meta = await client.get(f"{BASE_URL}/.well-known/oauth-authorization-server")
                endpoint = meta.json().get("revocation_endpoint") if meta.is_success else None
                if not isinstance(endpoint, str) or not endpoint.startswith(BASE_URL):
                    return False
                revoked = True
                for value, hint in (
                    (tokens.refresh_token, "refresh_token"),
                    (tokens.access_token, "access_token"),
                ):
                    response = await client.post(
                        endpoint,
                        data={
                            "token": value,
                            "token_type_hint": hint,
                            "client_id": tokens.client_id,
                        },
                    )
                    revoked = revoked and response.is_success
                return revoked
        except Exception:  # noqa: BLE001 - signing out never fails; only revocation can
            return False

    async def _access_token(self) -> str:
        tokens = self._tokens
        if tokens is None:
            raise SwiggyError("Connect your Swiggy account first")
        if tokens.expires_at - time.time() < 60:
            async with self._client(15.0) as client:
                # A public client (no secret) must identify itself on refresh too.
                response = await client.post(
                    f"{BASE_URL}/auth/token",
                    json={
                        "grant_type": "refresh_token",
                        "refresh_token": tokens.refresh_token,
                        "client_id": tokens.client_id,
                    },
                )
                if response.is_error:
                    self._tokens = None
                    raise SwiggyError("Swiggy sign-in expired. Connect your account again.")
                token = response.json()
            self._tokens = OAuthTokens(
                access_token=token["access_token"],
                # Some servers rotate refresh tokens; keep the old one if none is returned.
                refresh_token=token.get("refresh_token", tokens.refresh_token),
                expires_at=time.time() + int(token.get("expires_in", 432000)),
                client_id=tokens.client_id,
            )
        return self._tokens.access_token

    @staticmethod
    def _read_rpc_response(response: httpx.Response) -> dict:
        if response.is_error:
            raise SwiggyError(f"Swiggy MCP request failed (HTTP {response.status_code})")
        if "text/event-stream" in response.headers.get("content-type", ""):
            events = [
                line[6:].strip() for line in response.text.splitlines() if line.startswith("data: ")
            ]
            for event in reversed(events):
                try:
                    return httpx.Response(200, text=event).json()
                except ValueError:
                    continue
            raise SwiggyError("Swiggy returned an unreadable MCP response")
        try:
            return response.json()
        except ValueError as error:
            raise SwiggyError("Swiggy returned an unreadable MCP response") from error

    async def _open_session(self, client: httpx.AsyncClient) -> dict[str, str]:
        """Initialize one MCP session and return the headers for its tool calls."""
        token = await self._access_token()
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        init = await client.post(
            SERVER_URL,
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "recipe-to-basket", "version": "0.1.0"},
                },
            },
        )
        init_result = self._read_rpc_response(init)
        if "error" in init_result:
            raise SwiggyError("Swiggy MCP session could not be initialized")
        session_id = init.headers.get("mcp-session-id")
        protocol_version = init_result.get("result", {}).get("protocolVersion")
        if session_id:
            headers["Mcp-Session-Id"] = session_id
        if protocol_version:
            headers["MCP-Protocol-Version"] = protocol_version
        notice = await client.post(
            SERVER_URL,
            headers=headers,
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        )
        if notice.is_error:
            raise SwiggyError("Swiggy MCP session could not be initialized")
        return headers

    def _tool_data(self, name: str, envelope: dict) -> dict:
        failed = f"Swiggy could not complete {name}"
        if "error" in envelope:
            raise SwiggyError(failed)
        payload = envelope.get("result") or {}
        if payload.get("isError"):
            for block in payload.get("content", []):
                if block.get("type") == "text" and block.get("text"):
                    raise SwiggyError(f"{failed}: {str(block['text'])[:200]}")
            raise SwiggyError(failed)
        structured = payload.get("structuredContent")
        if isinstance(structured, dict):
            if structured.get("success") is False:
                message = (structured.get("error") or {}).get("message") or structured.get(
                    "message"
                )
                raise SwiggyError(f"{failed}: {message}" if message else failed)
            return structured.get("data", structured)
        for block in payload.get("content", []):
            if block.get("type") == "text":
                try:
                    data = httpx.Response(200, text=block["text"]).json()
                except ValueError:
                    continue
                if data.get("success") is False:
                    raise SwiggyError(failed)
                return data.get("data", data)
        raise SwiggyError(f"Swiggy returned no structured result for {name}")

    async def call_tools(self, calls: list[tuple[str, dict]], timeout: float = 30.0) -> list[dict]:
        """Run several tools in one MCP session, in order: one handshake, not one per call.

        A lost or timed-out connection raises TimeoutError, because the last call may have
        reached Swiggy: callers must look the outcome up, never resend blindly.
        """
        try:
            return await self._call_tools(calls, timeout)
        except httpx.TransportError as error:
            raise TimeoutError(f"Swiggy did not answer ({type(error).__name__})") from error

    async def _call_tools(self, calls: list[tuple[str, dict]], timeout: float) -> list[dict]:
        results = []
        async with self._client(timeout) as client:
            headers = await self._open_session(client)
            for index, (name, arguments) in enumerate(calls, start=2):
                response = await client.post(
                    SERVER_URL,
                    headers=headers,
                    json={
                        "jsonrpc": "2.0",
                        "id": index,
                        "method": "tools/call",
                        "params": {"name": name, "arguments": arguments},
                    },
                )
                results.append(self._tool_data(name, self._read_rpc_response(response)))
        return results

    async def call_tool(self, name: str, arguments: dict) -> dict:
        return (await self.call_tools([(name, arguments)]))[0]

    async def get_cart(self) -> dict:
        return await self.call_tool("get_cart", {})

    async def update_cart(self, address_id: str, items: list[dict]) -> dict:
        if not address_id or not items:
            raise ValueError("A saved address and complete desired item list are required")
        return await self.call_tool(
            "update_cart", {"selectedAddressId": address_id, "items": items}
        )

    async def get_payment_options(self) -> dict:
        return await self.call_tool("get_payment_options", {})

    async def checkout(self, address_id: str, payment_method: str, **options: object) -> dict:
        if not address_id or payment_method not in {"UPI", "Cash", "COD", "SwiggyPay"}:
            raise ValueError("A saved address and documented payment method are required")
        return await self.call_tool(
            "checkout", {"addressId": address_id, "paymentMethod": payment_method, **options}
        )


swiggy_mcp = SwiggyMCP()
