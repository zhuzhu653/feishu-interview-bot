from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path


DEFAULT_KEYWORDS = [
    "LLM算法面经",
    "LLM算法工程师",
    "AI搜索面经",
    "RAG面经",
    "生成式推荐",
    "推荐算法面经",
    "算法手撕",
    "力扣高频",
    "牛客算法面经",
]


def load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().lstrip("\ufeff")
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def parse_csv(value: str | None, default: list[str]) -> list[str]:
    if not value:
        return list(default)
    items = [item.strip() for item in value.replace("，", ",").split(",")]
    return [item for item in items if item]


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "y", "on"}


@dataclass(frozen=True)
class Config:
    root: Path
    data_dir: Path
    export_dir: Path
    db_path: Path
    keywords: list[str] = field(default_factory=lambda: list(DEFAULT_KEYWORDS))
    crawl_limit_per_keyword: int = 20
    timezone: str = "Asia/Shanghai"

    xhs_mcp_url: str = "http://127.0.0.1:18060/mcp"
    xhs_search_tool: str = "search_feeds"
    xhs_detail_tool: str = "get_feed_detail"
    xhs_provider: str = "edge"
    xhs_cli_command: str = "xhs"
    xhs_cli_include_comments: bool = False
    xhs_edge_headless: bool = True
    xhs_edge_timeout_ms: int = 45000
    xhs_cookie: str = ""
    request_timeout_seconds: int = 60

    ocr_engine: str = "none"

    feishu_base_url: str = "https://open.feishu.cn"
    feishu_app_id: str = ""
    feishu_app_secret: str = ""
    feishu_folder_token: str = ""
    feishu_sync_mode: str = "drive_import"
    feishu_backend: str = "lark-cli"  # lark-cli | tenant | oauth
    feishu_kb_folder_name: str = "面试自动化知识库"
    feishu_kb_folder_token: str = ""
    feishu_doc_ids_map: dict[str, str] = field(default_factory=dict)
    feishu_user_mobile: str = ""
    feishu_user_email: str = ""

    # LLM
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_api_key: str = ""
    llm_model: str = "deepseek-chat"
    llm_timeout: int = 90
    llm_backup_base_url: str = ""
    llm_backup_api_key: str = ""
    llm_backup_model: str = "deepseek-chat"
    llm_backup_timeout: int = 90

    # Video pipeline
    video_auto_transcribe: bool = False
    whisper_model: str = "base"

    # Optional external crawler integration
    mediacrawler_root: str = "external/MediaCrawler"
    mediacrawler_data_path: str = "data/mediacrawler"

    @property
    def feishu_doc_ids(self) -> dict[str, str]:
        return dict(self.feishu_doc_ids_map)


def load_config(root: Path | None = None) -> Config:
    root = (root or Path.cwd()).resolve()
    load_dotenv(root / ".env")

    data_dir = root / "data"
    export_dir = root / "exports" / "latest"

    return Config(
        root=root,
        data_dir=data_dir,
        export_dir=export_dir,
        db_path=data_dir / "interview_kb.sqlite3",
        keywords=parse_csv(os.getenv("CRAWL_KEYWORDS"), DEFAULT_KEYWORDS),
        crawl_limit_per_keyword=int(os.getenv("CRAWL_LIMIT_PER_KEYWORD", "20")),
        xhs_mcp_url=os.getenv("XHS_MCP_URL", "http://127.0.0.1:18060/mcp"),
        xhs_search_tool=os.getenv("XHS_SEARCH_TOOL", "search_feeds"),
        xhs_detail_tool=os.getenv("XHS_DETAIL_TOOL", "get_feed_detail"),
        xhs_provider=os.getenv("XHS_PROVIDER", "edge").strip().lower(),
        xhs_cli_command=os.getenv("XHS_CLI_COMMAND", "xhs").strip(),
        xhs_cli_include_comments=env_bool("XHS_CLI_INCLUDE_COMMENTS", False),
        xhs_edge_headless=env_bool("XHS_EDGE_HEADLESS", True),
        xhs_edge_timeout_ms=int(os.getenv("XHS_EDGE_TIMEOUT_MS", "45000")),
        xhs_cookie=os.getenv("XHS_COOKIE", ""),
        request_timeout_seconds=int(os.getenv("REQUEST_TIMEOUT_SECONDS", "60")),
        ocr_engine=os.getenv("OCR_ENGINE", "none").strip().lower(),
        feishu_base_url=os.getenv("FEISHU_BASE_URL", "https://open.feishu.cn").rstrip("/"),
        feishu_app_id=os.getenv("FEISHU_APP_ID", ""),
        feishu_app_secret=os.getenv("FEISHU_APP_SECRET", ""),
        feishu_folder_token=normalize_feishu_folder_token(os.getenv("FEISHU_FOLDER_TOKEN", "")),
        feishu_sync_mode=os.getenv("FEISHU_SYNC_MODE", "drive_import").strip().lower(),
        feishu_backend=os.getenv("FEISHU_BACKEND", "lark-cli").strip().lower(),
        feishu_kb_folder_name=os.getenv("FEISHU_KB_FOLDER_NAME", "面试自动化知识库").strip(),
        feishu_kb_folder_token=os.getenv("FEISHU_KB_FOLDER_TOKEN", "").strip(),
        feishu_doc_ids_map=load_feishu_doc_ids(),
        feishu_user_mobile=os.getenv("FEISHU_USER_MOBILE", "").strip(),
        feishu_user_email=os.getenv("FEISHU_USER_EMAIL", "").strip(),
        video_auto_transcribe=env_bool("VIDEO_AUTO_TRANSCRIBE", False),
        whisper_model=os.getenv("WHISPER_MODEL", "base").strip(),
        mediacrawler_root=os.getenv("MEDIACRAWLER_ROOT", "external/MediaCrawler").strip(),
        mediacrawler_data_path=os.getenv("MEDIACRAWLER_DATA_PATH", "data/mediacrawler").strip(),
        llm_base_url=os.getenv("LLM_BASE_URL", "https://api.deepseek.com/v1").rstrip("/"),
        llm_api_key=os.getenv("LLM_API_KEY", ""),
        llm_model=os.getenv("LLM_MODEL", "deepseek-chat"),
        llm_timeout=int(os.getenv("LLM_TIMEOUT_SECONDS", "90")),
        llm_backup_base_url=os.getenv("LLM_BACKUP_BASE_URL", "").strip().rstrip("/"),
        llm_backup_api_key=os.getenv("LLM_BACKUP_API_KEY", "").strip(),
        llm_backup_model=os.getenv("LLM_BACKUP_MODEL", "deepseek-chat").strip() or "deepseek-chat",
        llm_backup_timeout=int(os.getenv("LLM_BACKUP_TIMEOUT_SECONDS", os.getenv("LLM_TIMEOUT_SECONDS", "90"))),
    )


FEISHU_DOC_ID_ENV_KEYS = [
    "index", "raw",
    "qa_basics", "qa_model", "qa_training", "qa_inference", "qa_agent_rag", "qa_recsys",
    "leetcode", "projects", "study", "daily", "single_link_index", "single_link",
]


def load_feishu_doc_ids() -> dict[str, str]:
    result: dict[str, str] = {}
    for key in FEISHU_DOC_ID_ENV_KEYS:
        env_name = f"FEISHU_{key.upper()}_DOC_ID"
        value = os.getenv(env_name, "").strip()
        if value:
            result[key] = value
    return result


def normalize_feishu_folder_token(value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    match = re.search(r"/folder/([^/?#]+)", value)
    if match:
        return match.group(1)
    return value


def ensure_dirs(config: Config) -> None:
    config.data_dir.mkdir(parents=True, exist_ok=True)
    config.export_dir.mkdir(parents=True, exist_ok=True)
    (config.root / "logs").mkdir(parents=True, exist_ok=True)
