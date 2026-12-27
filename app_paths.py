"""应用根目录与外部持久化数据路径管理。

严格兼容 PyInstaller 6.x `--onedir` 冻结模式：
冻结运行时 `sys.executable` 位于外层软件目录，而 `__file__` 位于 `_internal` 内部。
统一通过 `get_app_root()` 将 `data/app.db`、`data/config.json`、`data/error.log`
以及默认 `直播中控归档/` 全部定位在 `.exe` 同级外部目录，方便直接备份或迁移。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def get_app_root() -> Path:
    """返回应用程序外部根目录（冻结模式下为 .exe 所在目录，源码模式下为项目根目录）。"""
    override = os.environ.get("LIVE_DESK_APP_ROOT", "").strip()
    if override:
        return Path(override).resolve()
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def get_data_dir() -> Path:
    """返回并确保创建 `./data` 外部数据目录。"""
    data_dir = get_app_root() / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def get_db_path() -> Path:
    """返回 SQLite 数据库路径 `./data/app.db`。"""
    return get_data_dir() / "app.db"


def get_config_path() -> Path:
    """返回本地配置文件路径 `./data/config.json`。"""
    return get_data_dir() / "config.json"


def get_error_log_path() -> Path:
    """返回全局异常日志路径 `./data/error.log`。"""
    return get_data_dir() / "error.log"


def get_default_archive_dir() -> Path:
    """返回默认本地归档根目录 `./直播中控归档/`。"""
    return get_app_root() / "直播中控归档"


def resolve_archive_root(custom_path: str | None = None) -> Path:
    """将用户配置的归档路径解析为绝对路径（相对路径统一基于 `get_app_root()`）。"""
    raw = (custom_path or "").strip()
    if not raw or raw in {".", "./直播中控归档", ".\\直播中控归档", "直播中控归档"}:
        target = get_default_archive_dir()
    else:
        candidate = Path(raw)
        target = candidate if candidate.is_absolute() else (get_app_root() / candidate)
    target = target.resolve()
    target.mkdir(parents=True, exist_ok=True)
    return target
