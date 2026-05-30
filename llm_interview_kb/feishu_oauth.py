"""Feishu OAuth 2.0 user_access_token flow.

\u4e2a\u4eba\u7248 my.feishu.cn \u7684\u81ea\u5efa\u5e94\u7528\u7528 tenant_access_token \u8c03\u4e0d\u52a8 drive API\uff0c
\u53ea\u80fd\u8d70 user_access_token\u3002\u672c\u6a21\u5757\u63d0\u4f9b\uff1a
- `login(config)`: \u8d77\u672c\u5730 HTTP \u56de\u8c03 \u2192 \u6253\u5f00\u6d4f\u89c8\u5668 \u2192 \u6362 token \u2192 \u5b58\u5165 data/feishu_token.json
- `get_user_access_token(config)`: \u8bfb\u53d6\u672c\u5730 token\uff0c\u5feb\u8fc7\u671f\u5219\u7528 refresh_token \u5237\u65b0

\u8bf7\u5728\u98de\u4e66\u5f00\u53d1\u8005\u540e\u53f0\u4e3a\u5e94\u7528\u6dfb\u52a0\u91cd\u5b9a\u5411 URL\uff1a
    http://localhost:8765/callback
"""

from __future__ import annotations

import http.server
import json
import secrets
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any

from .config import Config


REDIRECT_HOST = "localhost"
REDIRECT_PORT = 8765
REDIRECT_PATH = "/callback"
REDIRECT_URI = f"http://{REDIRECT_HOST}:{REDIRECT_PORT}{REDIRECT_PATH}"

# user_access_token \u9700\u8981\u7684 scope\u3002\u8bf7\u4e8b\u5148\u5728\u98de\u4e66\u540e\u53f0\u300c\u6743\u9650\u7ba1\u7406\u300d\u91cc\u5f00\u542f\u3002
DEFAULT_SCOPES = " ".join([
    "drive:drive",
    "docx:document",
    "offline_access",
])


class OAuthError(RuntimeError):
    pass


def token_path(config: Config) -> Path:
    return config.data_dir / "feishu_token.json"


def _load_token(config: Config) -> dict[str, Any]:
    path = token_path(config)
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def _save_token(config: Config, token: dict[str, Any]) -> None:
    path = token_path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(token, ensure_ascii=False, indent=2), encoding="utf-8")


def _exchange_code_for_token(config: Config, code: str) -> dict[str, Any]:
    return _post_token(
        config,
        {
            "grant_type": "authorization_code",
            "client_id": config.feishu_app_id,
            "client_secret": config.feishu_app_secret,
            "code": code,
            "redirect_uri": REDIRECT_URI,
        },
    )


def _refresh_token(config: Config, refresh_token: str) -> dict[str, Any]:
    return _post_token(
        config,
        {
            "grant_type": "refresh_token",
            "client_id": config.feishu_app_id,
            "client_secret": config.feishu_app_secret,
            "refresh_token": refresh_token,
        },
    )


def _post_token(config: Config, body: dict[str, str]) -> dict[str, Any]:
    url = config.feishu_base_url.rstrip("/") + "/open-apis/authen/v2/oauth/token"
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=config.request_timeout_seconds) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:  # type: ignore[attr-defined]
        raw = exc.read().decode("utf-8", errors="replace")
        raise OAuthError(f"Feishu OAuth HTTP {exc.code}: {raw}") from exc
    parsed = json.loads(raw)
    if parsed.get("code") not in (0, None):
        raise OAuthError(f"Feishu OAuth error: {parsed}")
    return parsed


def _normalize_token_response(resp: dict[str, Any]) -> dict[str, Any]:
    # v2 \u54cd\u5e94\u53ef\u80fd\u662f\uff1a{"code":0, "access_token":..., "expires_in":..., "refresh_token":..., "refresh_token_expires_in":..., "scope":..., "token_type":"Bearer"}
    # \u4e5f\u53ef\u80fd\u662f data \u5d4c\u5957\u3002\u90fd\u5151\u4e00\u4e0b\u3002
    payload = resp.get("data", resp)
    now = int(time.time())
    return {
        "access_token": payload.get("access_token"),
        "refresh_token": payload.get("refresh_token"),
        "scope": payload.get("scope", ""),
        "expires_at": now + int(payload.get("expires_in", 7200)) - 120,
        "refresh_expires_at": now + int(payload.get("refresh_token_expires_in", 86400 * 30)) - 600,
        "obtained_at": now,
    }


def login(config: Config) -> dict[str, Any]:
    """\u8d77\u672c\u5730\u56de\u8c03 \u2192 \u6d4f\u89c8\u5668\u6388\u6743 \u2192 \u6362 token \u2192 \u5b58\u5165\u672c\u5730\u3002"""
    if not config.feishu_app_id or not config.feishu_app_secret:
        raise OAuthError("\u8bf7\u5148\u5728 .env \u586b FEISHU_APP_ID / FEISHU_APP_SECRET")

    state = secrets.token_urlsafe(16)
    result: dict[str, Any] = {}

    class CallbackHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != REDIRECT_PATH:
                self.send_response(404)
                self.end_headers()
                return
            params = dict(urllib.parse.parse_qsl(parsed.query))
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            if params.get("state") != state:
                self.wfile.write("\u274c state \u4e0d\u5339\u914d\uff0c\u8bf7\u91cd\u8bd5\u3002".encode("utf-8"))
                result["error"] = "state mismatch"
                return
            if "code" not in params:
                self.wfile.write(f"\u274c \u6388\u6743\u5931\u8d25\uff1a{params}".encode("utf-8"))
                result["error"] = params.get("error_description") or "no code"
                return
            result["code"] = params["code"]
            self.wfile.write(
                "\u2705 \u6388\u6743\u6210\u529f\uff0c\u8bf7\u56de\u5230\u7ec8\u7aef\u67e5\u770b\u540e\u7eed\u5904\u7406\u3002\u53ef\u4ee5\u5173\u95ed\u672c\u9875\u9762\u3002".encode("utf-8")
            )

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A003, N802
            return  # silence

    server = http.server.HTTPServer((REDIRECT_HOST, REDIRECT_PORT), CallbackHandler)

    def serve() -> None:
        # \u4e00\u6b21\u6027\uff1a\u62ff\u5230 code \u540e\u5173\u95ed
        while "code" not in result and "error" not in result:
            server.handle_request()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()

    auth_url = (
        config.feishu_base_url.rstrip("/").replace("open.feishu.cn", "accounts.feishu.cn")
        + "/open-apis/authen/v1/authorize?"
        + urllib.parse.urlencode(
            {
                "app_id": config.feishu_app_id,
                "redirect_uri": REDIRECT_URI,
                "scope": DEFAULT_SCOPES,
                "state": state,
                "response_type": "code",
            }
        )
    )
    print(f"[oauth] \u6d4f\u89c8\u5668\u4f1a\u6253\u5f00\u4ee5\u4e0b\u94fe\u63a5\uff0c\u8bf7\u5728\u98de\u4e66\u8d26\u53f7\u4e0b\u70b9\u300c\u6388\u6743\u300d\uff1a\n{auth_url}\n")
    webbrowser.open(auth_url)

    thread.join(timeout=300)
    server.server_close()

    if result.get("error"):
        raise OAuthError(f"\u6388\u6743\u5931\u8d25\uff1a{result['error']}")
    if "code" not in result:
        raise OAuthError("\u6388\u6743\u8d85\u65f6\uff0c\u672a\u83b7\u5f97 code")

    token = _normalize_token_response(_exchange_code_for_token(config, result["code"]))
    if not token.get("access_token"):
        raise OAuthError(f"OAuth \u8fd4\u56de\u4e2d\u6ca1\u6709 access_token\uff1a{token}")
    _save_token(config, token)
    return token


def get_user_access_token(config: Config) -> str:
    """\u8fd4\u56de\u53ef\u7528\u7684 user_access_token\u3002\u5feb\u8fc7\u671f\u81ea\u52a8\u5237\u65b0\u3002\u672a\u767b\u5f55\u62a5\u9519\u3002"""
    token = _load_token(config)
    if not token:
        raise OAuthError("\u672a\u767b\u5f55\u98de\u4e66\u3002\u8bf7\u5148\u8fd0\u884c\uff1apython -m llm_interview_kb.cli feishu-login")
    now = int(time.time())
    if token.get("access_token") and now < int(token.get("expires_at", 0)):
        return token["access_token"]
    refresh = token.get("refresh_token")
    if not refresh:
        raise OAuthError("token \u5df2\u8fc7\u671f\u4e14\u6ca1\u6709 refresh_token\uff0c\u8bf7\u91cd\u65b0 feishu-login")
    if now >= int(token.get("refresh_expires_at", 0)):
        raise OAuthError("refresh_token \u4e5f\u8fc7\u671f\u4e86\uff0c\u8bf7\u91cd\u65b0 feishu-login")
    refreshed = _normalize_token_response(_refresh_token(config, refresh))
    if not refreshed.get("access_token"):
        raise OAuthError(f"\u5237\u65b0 token \u5931\u8d25\uff1a{refreshed}")
    _save_token(config, refreshed)
    return refreshed["access_token"]


def status(config: Config) -> dict[str, Any]:
    """\u8fd4\u56de\u672c\u5730 token \u72b6\u6001\u3002"""
    token = _load_token(config)
    if not token:
        return {"logged_in": False}
    now = int(time.time())
    return {
        "logged_in": True,
        "expires_in_seconds": max(0, int(token.get("expires_at", 0)) - now),
        "refresh_expires_in_seconds": max(0, int(token.get("refresh_expires_at", 0)) - now),
        "scope": token.get("scope", ""),
        "obtained_at": token.get("obtained_at"),
    }
