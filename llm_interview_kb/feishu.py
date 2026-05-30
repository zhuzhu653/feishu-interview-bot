from __future__ import annotations

import json
import mimetypes
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

from .config import Config


class FeishuError(RuntimeError):
    pass


@dataclass
class CreatedDocument:
    title: str
    document_id: str
    url: str = ""


class FeishuClient:
    def __init__(self, config: Config, user_access_token: str = ""):
        self.base_url = config.feishu_base_url.rstrip("/")
        self.app_id = config.feishu_app_id
        self.app_secret = config.feishu_app_secret
        self.folder_token = config.feishu_folder_token
        self.user_mobile = config.feishu_user_mobile
        self.user_email = config.feishu_user_email
        self.timeout_seconds = config.request_timeout_seconds
        self.user_access_token = user_access_token
        self._tenant_token: str = ""
        self._tenant_token_expire_at: float = 0

    def check_config(self) -> None:
        missing = []
        if not self.app_id:
            missing.append("FEISHU_APP_ID")
        if not self.app_secret:
            missing.append("FEISHU_APP_SECRET")
        if missing:
            raise FeishuError(f"Missing {', '.join(missing)} in .env")

    def tenant_access_token(self) -> str:
        self.check_config()
        if self._tenant_token and time.time() < self._tenant_token_expire_at - 120:
            return self._tenant_token
        data = self._request(
            "POST",
            "/open-apis/auth/v3/tenant_access_token/internal",
            body={"app_id": self.app_id, "app_secret": self.app_secret},
            auth=False,
        )
        token = data.get("tenant_access_token") or data.get("data", {}).get("tenant_access_token")
        if not token:
            raise FeishuError(f"Feishu token response missing token: {sanitize_response(data)}")
        self._tenant_token = token
        self._tenant_token_expire_at = time.time() + int(data.get("expire", 7200))
        return token

    def create_document(self, title: str) -> CreatedDocument:
        body: dict[str, Any] = {"title": title}
        if self.folder_token:
            body["folder_token"] = self.folder_token
        data = self._request("POST", "/open-apis/docx/v1/documents", body=body)
        document = data.get("document") or data.get("data", {}).get("document") or data.get("data", {})
        document_id = (
            document.get("document_id")
            or document.get("documentId")
            or document.get("obj_token")
            or data.get("document_id")
        )
        if not document_id:
            raise FeishuError(f"Create document response missing document_id: {sanitize_response(data)}")
        url = document.get("url") or document.get("web_url") or ""
        return CreatedDocument(title=title, document_id=document_id, url=url)

    def append_markdown_as_text(self, document_id: str, markdown: str) -> None:
        blocks = markdown_to_text_blocks(markdown)
        for chunk in _chunks(blocks, 40):
            self._request(
                "POST",
                f"/open-apis/docx/v1/documents/{document_id}/blocks/{document_id}/children",
                query={"document_revision_id": "-1"},
                body={"index": -1, "children": chunk},
            )

    def upload_markdown_and_import(self, title: str, markdown: str) -> dict[str, Any]:
        file_token = self._upload_all(f"{title}.md", markdown.encode("utf-8"))
        body: dict[str, Any] = {
            "file_extension": "md",
            "file_token": file_token,
            "type": "docx",
            "file_name": title,
        }
        if self.folder_token:
            body["point"] = {"mount_type": 1, "mount_key": self.folder_token}
        else:
            # mount_type=1 + mount_key="" 表示导入到机器人自己的 drive 根
            body["point"] = {"mount_type": 1, "mount_key": ""}
        return self._request("POST", "/open-apis/drive/v1/import_tasks", body=body)

    def poll_import_task(self, ticket: str, timeout: int = 120, interval: float = 1.5) -> dict[str, Any]:
        deadline = time.time() + timeout
        last: dict[str, Any] = {}
        while time.time() < deadline:
            resp = self._request("GET", f"/open-apis/drive/v1/import_tasks/{ticket}")
            result = resp.get("result") or resp
            last = result
            status = result.get("job_status")
            if status == 0:
                return result
            # 1/2 为进行中；其他均为失败
            if status not in (None, 0, 1, 2):
                raise FeishuError(f"Feishu import task failed (status={status}): {sanitize_response(result)}")
            time.sleep(interval)
        raise FeishuError(f"Feishu import task timeout after {timeout}s. Last status={sanitize_response(last)}")

    def import_markdown_blocking(self, title: str, markdown: str, timeout: int = 120) -> CreatedDocument:
        resp = self.upload_markdown_and_import(title, markdown)
        ticket = resp.get("ticket") or resp.get("data", {}).get("ticket")
        if not ticket:
            raise FeishuError(f"import_tasks did not return ticket: {sanitize_response(resp)}")
        result = self.poll_import_task(ticket, timeout=timeout)
        token = result.get("token") or result.get("data", {}).get("token")
        url = result.get("url") or result.get("data", {}).get("url") or ""
        if not token:
            raise FeishuError(f"import task finished but no docx token: {sanitize_response(result)}")
        # 当走 user_access_token 时文件已经归用户所有，无需再分享
        if not self.user_access_token:
            self.grant_user_edit_permission(token)
        return CreatedDocument(title=title, document_id=token, url=url)

    def grant_user_edit_permission(self, token: str, file_type: str = "docx") -> None:
        """将指定文档 editor 权限分享给 .env 中配置的用户（手机号优先）。"""
        member_type, member_id = "", ""
        if self.user_mobile:
            member_type, member_id = "mobile", self.user_mobile
        elif self.user_email:
            member_type, member_id = "email", self.user_email
        else:
            return
        body = {
            "member_type": member_type,
            "member_id": member_id,
            "perm": "edit",
            "notify_lark": False,
        }
        try:
            self._request(
                "POST",
                f"/open-apis/drive/v1/permissions/{token}/members",
                query={"type": file_type, "need_notification": "false"},
                body=body,
            )
        except FeishuError as exc:
            # 重复添加或文档未完全就绪都不阻断同步
            print(f"[warn] grant permission failed for {token}: {exc}")

    def delete_docx(self, document_id: str) -> None:
        try:
            self._request("DELETE", f"/open-apis/drive/v1/files/{document_id}", query={"type": "docx"})
        except FeishuError:
            # 重复/不存在都不阻断同步
            pass

    def sync_markdown(self, title: str, markdown: str, document_id: str = "", mode: str = "docx_blocks") -> CreatedDocument:
        if mode == "drive_import":
            # 如果已有旧 doc_id，先删除后重新导入，避免文件重复堆积
            if document_id:
                self.delete_docx(document_id)
            return self.import_markdown_blocking(title, markdown)
        doc = CreatedDocument(title=title, document_id=document_id)
        if not document_id:
            doc = self.create_document(title)
        self.append_markdown_as_text(doc.document_id, markdown)
        return doc

    def _upload_all(self, filename: str, content: bytes) -> str:
        fields = {
            "file_name": filename,
            "parent_type": "ccm_import_open",
            "parent_node": self.folder_token or "",
            "size": str(len(content)),
        }
        data, content_type = encode_multipart(fields, "file", filename, content)
        response = self._request(
            "POST",
            "/open-apis/drive/v1/medias/upload_all",
            raw_body=data,
            content_type=content_type,
        )
        file_token = (
            response.get("file_token")
            or response.get("data", {}).get("file_token")
            or response.get("data", {}).get("file", {}).get("file_token")
        )
        if not file_token:
            raise FeishuError(f"Upload response missing file_token: {sanitize_response(response)}")
        return file_token

    def _request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        query: dict[str, str] | None = None,
        auth: bool = True,
        raw_body: bytes | None = None,
        content_type: str = "application/json; charset=utf-8",
    ) -> dict[str, Any]:
        url = self.base_url + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        headers = {"Content-Type": content_type}
        if auth:
            if self.user_access_token:
                headers["Authorization"] = f"Bearer {self.user_access_token}"
            else:
                headers["Authorization"] = f"Bearer {self.tenant_access_token()}"
        data = raw_body
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            raise FeishuError(f"Feishu HTTP {exc.code}: {sanitize_text(raw)}") from exc
        except urllib.error.URLError as exc:
            raise FeishuError(f"Cannot reach Feishu API: {exc}") from exc
        if not raw.strip():
            return {}
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise FeishuError(f"Feishu returned non-JSON response: {sanitize_text(raw[:300])}") from exc
        code = parsed.get("code", 0)
        if code not in (0, "0"):
            raise FeishuError(f"Feishu API error: {sanitize_response(parsed)}")
        return parsed.get("data", parsed)


def markdown_to_text_blocks(markdown: str) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for raw_line in markdown.splitlines():
        line = raw_line.rstrip()
        if not line:
            blocks.append(_text_block(""))
            continue
        # Plain text blocks are the safest Feishu docx shape across app permissions.
        for part in _split_long_line(line, 1800):
            blocks.append(_text_block(part))
    return blocks or [_text_block("(empty)")]


def _text_block(content: str) -> dict[str, Any]:
    return {
        "block_type": 2,
        "text": {
            "elements": [
                {
                    "text_run": {
                        "content": content,
                        "text_element_style": {},
                    }
                }
            ],
            "style": {},
        },
    }


def _split_long_line(line: str, limit: int) -> list[str]:
    if len(line) <= limit:
        return [line]
    return [line[i : i + limit] for i in range(0, len(line), limit)]


def _chunks(items: list[dict[str, Any]], size: int):
    for index in range(0, len(items), size):
        yield items[index : index + size]


def encode_multipart(fields: dict[str, str], file_field: str, filename: str, content: bytes) -> tuple[bytes, str]:
    boundary = f"----llm-interview-kb-{int(time.time() * 1000)}"
    lines: list[bytes] = []
    for name, value in fields.items():
        lines.extend(
            [
                f"--{boundary}".encode(),
                f'Content-Disposition: form-data; name="{name}"'.encode(),
                b"",
                value.encode("utf-8"),
            ]
        )
    mime = mimetypes.guess_type(filename)[0] or "text/markdown"
    lines.extend(
        [
            f"--{boundary}".encode(),
            f'Content-Disposition: form-data; name="{file_field}"; filename="{filename}"'.encode(),
            f"Content-Type: {mime}".encode(),
            b"",
            content,
            f"--{boundary}--".encode(),
            b"",
        ]
    )
    return b"\r\n".join(lines), f"multipart/form-data; boundary={boundary}"


def sanitize_response(value: Any) -> str:
    return sanitize_text(json.dumps(value, ensure_ascii=False))


def sanitize_text(text: str) -> str:
    # Avoid accidentally echoing app credentials if an upstream error mirrors input.
    for token in ("app_secret", "tenant_access_token", "Authorization"):
        text = text.replace(token, "***")
    return text[:1000]

