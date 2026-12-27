"""本地归档文件夹管理与双 TXT 实时同步服务。

为勾选了 `归我负责` 的场次在 `./直播中控归档/{日期}/{直播间}_{时段}_{品牌}/` 下创建本地目录，
并实时写入/更新：
1. `本场配置总表.txt`（包含场次信息、品牌防错提示、扫号红绿灯状态、链接与秒杀列表、福袋规则）
2. `本场直播话术.txt`（包含本场口播话术与甲方临时叮嘱）
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app_paths import resolve_archive_root
from core.time_utils import format_time_for_folder

# Windows 禁止用于文件夹/文件名的字符：\ / : * ? " < > | 及控制字符
_WIN_ILLEGAL_CHARS_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


def sanitize_windows_name(name: str, fallback: str = "未命名") -> str:
    """清洗 Windows 10/11 非法文件名字符以及末尾空格/句点，杜绝 WinError 123。"""
    cleaned = _WIN_ILLEGAL_CHARS_RE.sub("_", (name or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    return cleaned or fallback


def build_session_archive_dir(
    schedule: dict[str, Any],
    custom_archive_root: str | None = None,
) -> Path:
    """计算某场次的标准归档目录路径（不主动落盘创建）。"""
    root = resolve_archive_root(custom_archive_root)
    date_folder = sanitize_windows_name(str(schedule.get("schedule_date", "") or "未定日期"), "未定日期")
    room = sanitize_windows_name(str(schedule.get("room_name", "") or "直播间"), "直播间")
    brand = sanitize_windows_name(str(schedule.get("brand_name", "") or "品牌"), "品牌")
    start_f = format_time_for_folder(str(schedule.get("start_time", "00:00")))
    end_f = format_time_for_folder(str(schedule.get("end_time", "24:00")))
    folder_name = f"{room}_{start_f}-{end_f}_{brand}"
    return root / date_folder / folder_name


def render_config_summary_txt(schedule: dict[str, Any]) -> str:
    """生成可读性极高的 `本场配置总表.txt` 文本内容。"""
    light_map = {
        "red": "🔴 红灯高危（务必优先核验扫号/换绑）",
        "yellow": "🟡 黄灯待办（请完成群对接与链接核对）",
        "green": "🟢 绿灯就绪（扫号与对接已确认）",
    }
    light_text = light_map.get(str(schedule.get("traffic_light", "yellow")), "🟡 待核验")
    links: list[dict[str, Any]] = schedule.get("links") or []
    bag: dict[str, Any] = schedule.get("lucky_bag") or {}

    lines: list[str] = [
        "============================================================",
        f"【本场配置总表】 {schedule.get('schedule_date', '')} | {schedule.get('room_name', '')} | {schedule.get('brand_name', '')}",
        "============================================================",
        f"直播时段：{schedule.get('start_time', '')} - {schedule.get('end_time', '')}",
        f"本场主播：{schedule.get('anchor_name', '') or '待定'}",
    ]
    if int(schedule.get("merged_count", 1) or 1) > 1 or schedule.get("merged_detail"):
        lines.append(
            f"连播合并：共合并 {schedule.get('merged_count', 1)} 段排班（{schedule.get('merged_detail', '')}）"
        )
    lines.extend(
        [
            f"职责状态：{'✓ 归我负责' if schedule.get('is_mine') else '未认领'} | "
            f"{'✓ 已进对接群' if schedule.get('in_group') else '✗ 未进对接群'} | "
            f"{'✓ 已扫号核验' if schedule.get('rebind_done') else '✗ 未扫号核验'} | "
            f"{'✓ 链接已核对' if schedule.get('links_checked') else '✗ 链接待核对'}",
            "",
            "-------------------- 【一、品牌防错与扫号红绿灯】 --------------------",
            f"扫号红绿灯：{light_text}",
            f"系统诊断  ：{schedule.get('traffic_reason', '') or '正常'}",
            f"发链接预设：{schedule.get('send_link_mode', '')}",
            f"新老货盘  ：{schedule.get('pallet_preset', '')}",
            f"换绑高危  ：{'⚠️ 是（高危换绑品牌，开播前严查授权/渠道号）' if schedule.get('rebind_high_risk') else '否（常规品牌）'}",
        ]
    )
    if (schedule.get("rebind_note") or "").strip():
        lines.append(f"防错备注  ：{schedule.get('rebind_note', '').strip()}")

    lines.extend(
        [
            "",
            "-------------------- 【二、商品链接与秒杀机制列表】 --------------------",
        ]
    )
    if not links:
        lines.append("（暂无商品链接记录）")
    else:
        for idx, item in enumerate(links, start=1):
            seq = item.get("seq", idx)
            name = str(item.get("name", "") or "").strip() or "未填商品名"
            pid = str(item.get("product_id", "") or "").strip() or "无ID"
            rule = str(item.get("flash_rule", "") or "").strip() or "常规上架"
            lines.append(f"{seq}. 【{name}】")
            lines.append(f"   - 商品ID  ：{pid}")
            lines.append(f"   - 秒杀机制：{rule}")

    lines.extend(
        [
            "",
            "-------------------- 【三、福袋规则】 --------------------",
        ]
    )
    has_bag = any(str(bag.get(k, "") or "").strip() for k in ("prize", "condition", "duration", "count"))
    if not has_bag:
        lines.append("（暂无福袋配置）")
    else:
        lines.append(f"福袋奖品  ：{bag.get('prize', '') or '未注明'}")
        lines.append(f"口令/条件 ：{bag.get('condition', '') or '未注明'}")
        lines.append(f"发放时长  ：{bag.get('duration', '') or '未注明'}")
        lines.append(f"份数/备注 ：{bag.get('count', '') or '未注明'}")

    lines.append("")
    return "\r\n".join(lines)


def render_live_script_txt(schedule: dict[str, Any]) -> str:
    """生成 `本场直播话术.txt` 文本内容。"""
    script_body = str(schedule.get("live_script", "") or "").strip()
    lines = [
        "============================================================",
        f"【本场直播话术与临时叮嘱】 {schedule.get('schedule_date', '')} | {schedule.get('room_name', '')} | {schedule.get('brand_name', '')}",
        f"直播时段：{schedule.get('start_time', '')} - {schedule.get('end_time', '')} | 主播：{schedule.get('anchor_name', '') or '待定'}",
        "============================================================",
        "",
        script_body if script_body else "（暂未录入本场直播话术或临时叮嘱）",
        "",
    ]
    return "\r\n".join(lines)


def sync_session_archive_files(
    schedule: dict[str, Any],
    custom_archive_root: str | None = None,
    force_create: bool = False,
) -> Path | None:
    """将场次最新数据同步写入本地归档文件夹下的 `本场配置总表.txt` 和 `本场直播话术.txt`。

    默认在 `is_mine == 1` 或 `force_create == True` 或已有 `archive_dir` 存在时创建/更新。
    """
    existing_dir_str = str(schedule.get("archive_dir", "") or "").strip()
    is_mine = bool(schedule.get("is_mine", 0))

    if existing_dir_str:
        target_dir = Path(existing_dir_str)
    else:
        target_dir = build_session_archive_dir(schedule, custom_archive_root)

    if not (is_mine or force_create or (existing_dir_str and target_dir.exists())):
        return None

    target_dir = build_session_archive_dir(schedule, custom_archive_root)
    target_dir.mkdir(parents=True, exist_ok=True)

    summary_file = target_dir / "本场配置总表.txt"
    script_file = target_dir / "本场直播话术.txt"

    summary_file.write_text(render_config_summary_txt(schedule), encoding="utf-8")
    script_file.write_text(render_live_script_txt(schedule), encoding="utf-8")
    return target_dir
