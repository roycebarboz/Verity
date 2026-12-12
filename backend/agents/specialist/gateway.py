"""Calls tools on the Tool gateway with the specialist's machine token (MCP over HTTP).

The token is fetched when the client is built, at start-up, with the Cognito client_credentials
grant; a 401/403 mid-life fetches a fresh one once and retries.
"""

import json
import logging
import uuid

import httpx

logger = logging.getLogger(__name__)


class GatewayClient:
    def __init__(
        self,
        *,
        url: str,
        token_endpoint: str,
        scope: str,
        client_id: str,
        client_secret: str,
        http: httpx.Client | None = None,
    ):
        self._url = url
        self._token_endpoint = token_endpoint
        self._scope = scope
        self._credentials = (client_id, client_secret)
        self._http = http or httpx.Client(timeout=30.0)
        self._token = self._fetch_token()

    def _fetch_token(self) -> str:
        resp = self._http.post(
            self._token_endpoint,
            data={"grant_type": "client_credentials", "scope": self._scope},
            auth=self._credentials,
        )
        resp.raise_for_status()
        return resp.json()["access_token"]

    def _post(self, body: dict) -> httpx.Response:
        return self._http.post(
            self._url,
            json=body,
            headers={
                "Authorization": f"Bearer {self._token}",
                "Accept": "application/json, text/event-stream",  # required by MCP streamable-HTTP
            },
        )

    def call_tool(self, name: str, arguments: dict) -> dict:
        """Call `<target>___<tool>`; returns the tool's JSON result, or {"error": ...}."""
        body = {
            "jsonrpc": "2.0",
            "id": str(uuid.uuid4()),
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }
        try:
            resp = self._post(body)
            if resp.status_code in (401, 403):
                self._token = self._fetch_token()
                resp = self._post(body)
            resp.raise_for_status()
            payload = resp.json()
        except httpx.HTTPError as e:
            logger.error("gateway call %s failed: %s", name, e)
            return {"error": f"gateway call failed: {e}"}

        if "error" in payload:
            return {"error": payload["error"].get("message", str(payload["error"]))}
        for item in payload.get("result", {}).get("content", []):
            if item.get("type") == "text":
                try:
                    return json.loads(item["text"])
                except json.JSONDecodeError:
                    return {"result": item["text"]}
        return {"error": "the gateway returned no content"}
