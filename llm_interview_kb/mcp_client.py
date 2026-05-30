from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any


class MCPError(RuntimeError):
    pass


class MCPClient:
    def __init__(self, endpoint: str, timeout_seconds: int = 60):
        self.endpoint = endpoint.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self._request_id = 0
        self._initialized = False

    def _next_id(self) -> int:
        self._request_id += 1
        return self._request_id

    def _post_json(self, payload: dict[str, Any]) -> dict[str, Any]:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            self.endpoint,
            data=body,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                content_type = resp.headers.get("Content-Type", "")
        except urllib.error.URLError as exc:
            raise MCPError(f"Cannot reach Xiaohongshu MCP at {self.endpoint}: {exc}") from exc

        if "text/event-stream" in content_type or raw.lstrip().startswith("event:"):
            data_lines = []
            for line in raw.splitlines():
                if line.startswith("data:"):
                    data_lines.append(line.removeprefix("data:").strip())
            raw = "\n".join(data_lines).strip() or raw

        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise MCPError(f"MCP returned non-JSON response: {raw[:300]}") from exc

        if "error" in parsed:
            raise MCPError(str(parsed["error"]))
        return parsed

    def initialize(self) -> None:
        if self._initialized:
            return
        payload = {
            "jsonrpc": "2.0",
            "id": self._next_id(),
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "llm-interview-kb", "version": "0.1.0"},
            },
        }
        self._post_json(payload)
        self._initialized = True

    def list_tools(self) -> dict[str, Any]:
        self.initialize()
        payload = {"jsonrpc": "2.0", "id": self._next_id(), "method": "tools/list"}
        return self._post_json(payload).get("result", {})

    def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        self.initialize()
        payload = {
            "jsonrpc": "2.0",
            "id": self._next_id(),
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }
        result = self._post_json(payload).get("result")
        return unwrap_mcp_content(result)


def unwrap_mcp_content(result: Any) -> Any:
    if isinstance(result, dict) and "content" in result:
        content = result.get("content") or []
        texts: list[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                texts.append(str(item.get("text", "")))
            elif isinstance(item, str):
                texts.append(item)
        joined = "\n".join(texts).strip()
        if not joined:
            return result
        try:
            return json.loads(joined)
        except json.JSONDecodeError:
            return joined
    return result

