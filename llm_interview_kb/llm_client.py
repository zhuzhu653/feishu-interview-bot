"""OpenAI-compatible LLM client with SJTU defaults and pluggable fallback."""
from __future__ import annotations

import json
import os
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

# 校园网环境下 SJTU API 证书链不完整，需要跳过验证
_SSL_CTX = ssl.create_default_context()
_SSL_CTX.check_hostname = False
_SSL_CTX.verify_mode = ssl.CERT_NONE


class LLMError(RuntimeError):
    pass


@dataclass
class LLMConfig:
    base_url: str
    api_key: str
    model: str
    timeout: int = 90
    provider_label: str = "主 LLM"

    @classmethod
    def from_env(cls) -> "LLMConfig":
        base_url = os.getenv("LLM_BASE_URL", "https://api.deepseek.com/v1").rstrip("/")
        api_key = os.getenv("LLM_API_KEY", "")
        model = os.getenv("LLM_MODEL", "deepseek-chat")
        timeout = int(os.getenv("LLM_TIMEOUT_SECONDS", "90"))
        return cls(base_url=base_url, api_key=api_key, model=model, timeout=timeout, provider_label="主 LLM")

    @classmethod
    def backup_from_env(cls) -> "LLMConfig | None":
        base_url = os.getenv("LLM_BACKUP_BASE_URL", "").strip().rstrip("/")
        api_key = os.getenv("LLM_BACKUP_API_KEY", "").strip()
        model = os.getenv("LLM_BACKUP_MODEL", "deepseek-chat").strip() or "deepseek-chat"
        timeout = int(os.getenv("LLM_BACKUP_TIMEOUT_SECONDS", os.getenv("LLM_TIMEOUT_SECONDS", "90")))
        if not (base_url and api_key):
            return None
        return cls(base_url=base_url, api_key=api_key, model=model, timeout=timeout, provider_label="DeepSeek 兜底")

    def is_configured(self) -> bool:
        return bool(self.api_key)


class LLMClient:
    def __init__(self, config: LLMConfig | None = None, allow_fallback: bool = True):
        self.config = config or LLMConfig.from_env()
        self.allow_fallback = allow_fallback
        self.last_provider = self.config.provider_label
        self.last_model = self.config.model
        self.last_primary_error = ""

    def chat(
        self,
        prompt: str,
        system: str = "You are a helpful assistant specialized in LLM interview preparation.",
        model: str | None = None,
        max_tokens: int = 2048,
        temperature: float = 0.3,
    ) -> str:
        if not self.config.is_configured():
            raise LLMError("LLM_API_KEY is empty. Configure .env first.")

        try:
            reply = self._chat_once(
                self.config,
                prompt=prompt,
                system=system,
                model=model or self.config.model,
                max_tokens=max_tokens,
                temperature=temperature,
            )
            self.last_provider = self.config.provider_label
            self.last_model = model or self.config.model
            self.last_primary_error = ""
            record_runtime_status(self.last_provider, self.config, self.last_model)
            return reply
        except LLMError as primary_exc:
            backup = LLMConfig.backup_from_env()
            if not self.allow_fallback or not backup or same_endpoint(self.config, backup):
                record_runtime_status("主 LLM 调用失败", self.config, model or self.config.model, str(primary_exc))
                raise
            try:
                reply = self._chat_once(
                    backup,
                    prompt=prompt,
                    system=system,
                    model=backup.model,
                    max_tokens=max_tokens,
                    temperature=temperature,
                )
            except LLMError as backup_exc:
                record_runtime_status("主 LLM 和 DeepSeek 兜底均失败", backup, backup.model, f"主 LLM: {primary_exc}; 兜底: {backup_exc}")
                raise LLMError(f"主 LLM 失败：{primary_exc}；DeepSeek 兜底也失败：{backup_exc}") from backup_exc
            self.last_provider = backup.provider_label
            self.last_model = backup.model
            self.last_primary_error = str(primary_exc)
            record_runtime_status(self.last_provider, backup, backup.model, str(primary_exc))
            return reply

    def _chat_once(
        self,
        config: LLMConfig,
        prompt: str,
        system: str,
        model: str,
        max_tokens: int,
        temperature: float,
    ) -> str:
        if not config.is_configured():
            raise LLMError(f"{config.provider_label} API key is empty.")

        body = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "stream": False,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        data = json.dumps(body).encode("utf-8")
        url = f"{config.base_url}/chat/completions"
        req = urllib.request.Request(
            url,
            data=data,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {config.api_key}",
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=config.timeout, context=_SSL_CTX) as resp:
                payload = json.loads(resp.read().decode("utf-8", errors="ignore"))
        except urllib.error.HTTPError as exc:
            body_text = exc.read().decode("utf-8", errors="ignore") if hasattr(exc, "read") else ""
            raise LLMError(f"HTTP {exc.code}: {body_text[:400]}") from exc
        except urllib.error.URLError as exc:
            raise LLMError(f"Network error: {exc}. Check VPN / 校园网.") from exc
        except (TimeoutError, OSError) as exc:
            raise LLMError(f"Timeout/IO: {exc}. 提升 LLM_TIMEOUT_SECONDS 或重试。") from exc

        try:
            choice = payload["choices"][0]
            msg = choice.get("message") or {}
            text = msg.get("content")
            # 部分 reasoning 模型把答案塞在 reasoning_content / reasoning
            if not text:
                text = msg.get("reasoning_content") or msg.get("reasoning") or ""
            if not text:
                text = choice.get("text") or ""
            return (text or "").strip()
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"Unexpected LLM response: {str(payload)[:400]}") from exc

    def list_models(self) -> list[str]:
        url = f"{self.config.base_url}/models"
        req = urllib.request.Request(
            url,
            headers={"Authorization": f"Bearer {self.config.api_key}"},
        )
        try:
            with urllib.request.urlopen(req, timeout=self.config.timeout, context=_SSL_CTX) as resp:
                payload = json.loads(resp.read().decode("utf-8", errors="ignore"))
        except Exception as exc:
            raise LLMError(f"List models failed: {exc}") from exc
        return [item.get("id", "") for item in payload.get("data", []) if item.get("id")]


def same_endpoint(a: LLMConfig, b: LLMConfig) -> bool:
    return a.base_url.rstrip("/") == b.base_url.rstrip("/") and a.model == b.model


def runtime_status_path() -> Path:
    return Path.cwd() / "data" / "llm_runtime_status.json"


def record_runtime_status(provider: str, config: LLMConfig, model: str, primary_error: str = "") -> None:
    path = runtime_status_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "provider": provider,
            "base_url": config.base_url,
            "model": model,
            "primary_error": primary_error[:500],
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        return


def runtime_status() -> dict:
    path = runtime_status_path()
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def quick_check() -> dict:
    cfg = LLMConfig.from_env()
    if not cfg.is_configured():
        return {"ok": False, "error": "LLM_API_KEY not set"}
    client = LLMClient(cfg)
    try:
        models = client.list_models()
        reply = client.chat("用一句话自我介绍。", max_tokens=64)
        return {"ok": True, "models": models, "sample_reply": reply, "model": client.last_model, "provider": client.last_provider}
    except LLMError as exc:
        return {"ok": False, "error": str(exc)}
