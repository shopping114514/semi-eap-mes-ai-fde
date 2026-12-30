"""应用配置：读取 .env 中的大模型与数据库参数（Provider 无关）。"""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """全局配置；环境变量优先级高于 .env 文件。"""

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_api_key: str = ""
    llm_model: str = "deepseek-chat"
    use_mock_llm: bool = True
    database_path: str = "data/semi_fde.db"

    @property
    def effective_mock_llm(self) -> bool:
        """无 API Key 或显式开启 USE_MOCK_LLM 时走离线确定性 Mock。"""
        return self.use_mock_llm or not self.llm_api_key.strip()

    def resolve_db_path(self, override: str | Path | None = None) -> Path:
        """将相对数据库路径解析为项目根目录下的绝对路径。"""
        raw = Path(override) if override is not None else Path(self.database_path)
        return raw if raw.is_absolute() else (PROJECT_ROOT / raw)


settings = Settings()
