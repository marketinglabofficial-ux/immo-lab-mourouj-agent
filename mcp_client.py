"""Minimal MCP Streamable HTTP client for Immo Lab CRM."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any


class ImmoLabMCPClient:
    def __init__(self, url: str, token: str, timeout: int = 25) -> None:
        self.url = url
        self.token = token
        self.timeout = timeout
        self.session_id: str | None = None
        self._req_id = 0

    def _next_id(self) -> int:
        self._req_id += 1
        return self._req_id

    @staticmethod
    def _parse_body(raw: str) -> dict[str, Any]:
        raw = raw.strip()
        if not raw:
            return {}
        if raw.startswith("{"):
            return json.loads(raw)
        # Handle text/event-stream responses
        last_obj: dict[str, Any] = {}
        for line in raw.splitlines():
            if line.startswith("data:"):
                chunk = line[5:].strip()
                if chunk:
                    parsed = json.loads(chunk)
                    if isinstance(parsed, dict):
                        last_obj = parsed
        return last_obj

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {self.token}",
        }
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        req = urllib.request.Request(
            self.url,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                sid = resp.headers.get("Mcp-Session-Id") or resp.headers.get("mcp-session-id")
                if sid:
                    self.session_id = sid
                raw = resp.read().decode("utf-8", errors="replace")
                return self._parse_body(raw)
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"MCP HTTP {exc.code}: {err_body[:400]}") from exc

    def connect(self) -> dict[str, Any]:
        res = self._post(
            {
                "jsonrpc": "2.0",
                "id": self._next_id(),
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "immo-lab-mourouj-agent", "version": "1.0.0"},
                },
            }
        )
        if "error" in res:
            raise RuntimeError(f"MCP initialize error: {res['error']}")
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return res.get("result", {})

    def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        res = self._post(
            {
                "jsonrpc": "2.0",
                "id": self._next_id(),
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            }
        )
        if "error" in res:
            raise RuntimeError(f"MCP tool '{name}' error: {res['error']}")
        result = res.get("result", {})
        if result.get("isError"):
            raise RuntimeError(f"MCP tool '{name}' returned error: {result}")
        content = result.get("content", [])
        if content and content[0].get("type") == "text":
            text = content[0].get("text", "")
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return text
        return result

    def list_all_prospects(self) -> list[dict[str, Any]]:
        prospects: list[dict[str, Any]] = []
        for category in ("RENT", "SALE"):
            data = self.call_tool("search_prospects", {"category": category, "limit": 100})
            if isinstance(data, dict):
                prospects.extend(data.get("prospects", []))
        return prospects

    def create_prospect(self, prospect: dict[str, Any]) -> dict[str, Any]:
        return self.call_tool("create_prospect", prospect)

    def update_prospect(self, prospect_id: str, fields: dict[str, Any]) -> dict[str, Any]:
        payload = {"id": prospect_id, **fields}
        return self.call_tool("update_prospect", payload)

    def delete_prospect(self, prospect_id: str) -> dict[str, Any]:
        return self.call_tool("delete_prospect", {"id": prospect_id})

    def upload_photos(
        self,
        target_type: str,
        query: str,
        photos: list[str | dict[str, Any]],
        replace_existing: bool = False,
    ) -> dict[str, Any]:
        return self.call_tool(
            "upload_photos",
            {
                "targetType": target_type,
                "query": query,
                "photos": photos[:10],
                "replaceExisting": replace_existing,
            },
        )
