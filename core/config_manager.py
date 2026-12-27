"""本地持久化配置管理 (`./data/config.json`)。

管理 Gemini API Key、默认模型名称 (`gemini-2.5-flash`)、可选网络代理地址、
默认本地归档文件夹路径等参数。在未配置 API Key 时保证所有纯手动功能开箱即用。
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import Any

from app_paths import get_config_path

DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"


@dataclass
class AppConfig:
    gemini_api_key: str = ""
    gemini_model: str = DEFAULT_GEMINI_MODEL
    proxy_url: str = ""
    archive_root: str = "./直播中控归档"
    operator_name: str = "中控台"
    only_show_mine: bool = False

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "AppConfig":
        model = str(raw.get("gemini_model", DEFAULT_GEMINI_MODEL) or "").strip() or DEFAULT_GEMINI_MODEL
        archive = str(raw.get("archive_root", "./直播中控归档") or "").strip() or "./直播中控归档"
        return cls(
            gemini_api_key=str(raw.get("gemini_api_key", "") or "").strip(),
            gemini_model=model,
            proxy_url=str(raw.get("proxy_url", "") or "").strip(),
            archive_root=archive,
            operator_name=str(raw.get("operator_name", "中控台") or "中控台").strip(),
            only_show_mine=bool(raw.get("only_show_mine", False)),
        )


class ConfigManager:
    """线程友好的本地 JSON 配置读写器。"""

    @staticmethod
    def load() -> AppConfig:
        cfg_path = get_config_path()
        if not cfg_path.exists():
            cfg = AppConfig()
            ConfigManager.save(cfg)
            return cfg
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return AppConfig.from_dict(data)
        except Exception:
            pass
        return AppConfig()

    @staticmethod
    def save(config: AppConfig) -> None:
        cfg_path = get_config_path()
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        payload = asdict(config)
        if not payload.get("gemini_model"):
            payload["gemini_model"] = DEFAULT_GEMINI_MODEL
        tmp_path = cfg_path.with_suffix(".json.tmp")
        tmp_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp_path.replace(cfg_path)
