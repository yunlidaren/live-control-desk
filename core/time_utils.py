"""时间解析与区间运算工具。

专门解决直播排班表常见的 `24:00`、`23:59`、全角冒号 `：`、单数字小时 `9:00`、
以及连字符 `10:00-14:00` / `22:00~24:00` 等格式，严禁直接对 `24:00` 调用 `datetime.strptime`
导致 `ValueError: unconverted data remains` 或 `hour must be in 0..23` 崩溃。
"""

from __future__ import annotations

import re

_RANGE_SPLIT_RE = re.compile(r"\s*(?:--|—|–|~|～|至|到|-)\s*")
_TIME_TOKEN_RE = re.compile(r"^(\d{1,2})\s*[:：点时.]\s*(\d{1,2})?$")
_COMPACT_TIME_RE = re.compile(r"^(\d{2})(\d{2})$")


def normalize_time_str(raw: str, default: str = "00:00") -> str:
    """将任意常见时间字符串标准化为 `HH:MM`，完整兼容 `24:00` 与 `23:59`。

    若输入无效，抛出带有中文说明的 `ValueError`，或当输入为空时返回 `default`。
    """
    text = (raw or "").strip()
    if not text:
        return default

    # 兼容中文后缀或多余空白
    text = text.replace("：", ":").replace("分", "").strip()
    if text in {"24", "24:0", "24:00", "24点", "24时"}:
        return "24:00"

    # 纯小时，例如 "9" 或 "14"
    if text.isdigit() and len(text) <= 2:
        hour = int(text)
        if hour == 24:
            return "24:00"
        if 0 <= hour <= 23:
            return f"{hour:02d}:00"

    m = _COMPACT_TIME_RE.match(text)
    if m:
        hour, minute = int(m.group(1)), int(m.group(2))
    else:
        m2 = _TIME_TOKEN_RE.match(text)
        if not m2:
            raise ValueError(f"无法识别的时间格式: {raw!r}（示例: 10:00、23:59、24:00）")
        hour = int(m2.group(1))
        minute = int(m2.group(2) or "0")

    if hour == 24 and minute == 0:
        return "24:00"
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"时间超出有效范围: {raw!r}（支持 00:00 ~ 24:00）")
    return f"{hour:02d}:{minute:02d}"


def try_normalize_time_str(raw: str, fallback: str = "00:00") -> str:
    """安全版时间标准化：若解析失败则回退到 `fallback`，绝不崩溃。"""
    try:
        return normalize_time_str(raw, default=fallback)
    except ValueError:
        return fallback


def split_time_range(raw_range: str) -> tuple[str, str]:
    """将 `10:00-14:00` / `22:00-24:00` 拆分为 `(start_time, end_time)`。"""
    cleaned = (raw_range or "").strip()
    if not cleaned:
        return "00:00", "00:00"
    parts = [p.strip() for p in _RANGE_SPLIT_RE.split(cleaned) if p.strip()]
    if len(parts) >= 2:
        start = try_normalize_time_str(parts[0], "00:00")
        end = try_normalize_time_str(parts[1], "24:00" if "24" in parts[1] else "23:59")
        return start, end
    single = try_normalize_time_str(cleaned, "00:00")
    return single, single


def normalize_start_end(start_raw: str, end_raw: str) -> tuple[str, str]:
    """同时清洗 `start_time` 与 `end_time`（兼容 AI 把 `10:00-14:00` 塞进 `start_time` 的异常情况）。"""
    s_text = (start_raw or "").strip()
    e_text = (end_raw or "").strip()

    if not e_text and _RANGE_SPLIT_RE.search(s_text):
        return split_time_range(s_text)
    if _RANGE_SPLIT_RE.search(s_text) and len(_RANGE_SPLIT_RE.split(s_text)) >= 2:
        s_part, e_part = split_time_range(s_text)
        start = s_part
        end = try_normalize_time_str(e_text, e_part) if e_text else e_part
        return start, end

    start = try_normalize_time_str(s_text, "00:00")
    end_fallback = "24:00" if "24" in e_text else "23:59"
    end = try_normalize_time_str(e_text, end_fallback) if e_text else end_fallback
    return start, end


def time_to_minutes(time_str: str, is_end: bool = False) -> int:
    """将时间字符串转换为距当日 00:00 的分钟数（`24:00` -> `1440`）。"""
    norm = try_normalize_time_str(time_str, "24:00" if is_end else "00:00")
    if norm == "24:00":
        return 1440
    hour_s, min_s = norm.split(":")
    minutes = int(hour_s) * 60 + int(min_s)
    if is_end and minutes == 0:
        return 1440
    return minutes


def interval_to_minutes(start_time: str, end_time: str) -> tuple[int, int]:
    """将 `(start_time, end_time)` 转为分钟区间 `(start_min, end_min)`，自动兼容跨零点排班。"""
    s_min = time_to_minutes(start_time, is_end=False)
    e_min = time_to_minutes(end_time, is_end=True)
    if e_min < s_min:
        # 例如 22:00 - 02:00 跨零点场次
        e_min += 1440
    return s_min, e_min


def minutes_to_time_str(minutes: int, prefer_24_at_midnight: bool = True) -> str:
    """将分钟数还原为 `HH:MM` 字符串。"""
    if minutes == 1440 and prefer_24_at_midnight:
        return "24:00"
    wrapped = minutes % 1440
    return f"{wrapped // 60:02d}:{wrapped % 60:02d}"


def format_time_for_folder(time_str: str) -> str:
    """将 `10:00` / `24:00` 转为适合 Windows 文件夹命名的 `1000` / `2400`（剔除非法冒号）。"""
    norm = try_normalize_time_str(time_str, "00:00")
    return norm.replace(":", "")
