"""排班核心防错引擎：
1. 【品牌常驻档案库】自动匹配与继承（新品牌自动建默认档案，老品牌自动继承发链接、新老货盘预设、换绑高危配置）
2. 【同房间同品牌连播合并引擎】（自动识别同一直播间、同一品牌无缝相连或重叠的多段主播排班并合并为一场中控任务，不丢任何已录入链接/话术）
3. 【扫号红绿灯计算引擎】（综合换绑高危属性、同房间跨品牌无缝切号间隔、时间冲突、对接群与扫号核验进度，计算红/黄/绿灯及中文预警原因）
4. 【归我负责自动归档】（自动为 `归我负责` 的场次生成本地归档文件夹及双 TXT 文件）
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from core.database import DatabaseManager
from core.time_utils import interval_to_minutes, minutes_to_time_str, normalize_start_end
from services.archive_service import sync_session_archive_files


def _merge_anchor_names(a1: str, a2: str) -> str:
    tokens: list[str] = []
    for raw in (a1, a2):
        for part in str(raw or "").replace("、", "/").replace(",", "/").split("/"):
            p = part.strip()
            if p and p not in tokens:
                tokens.append(p)
    return " / ".join(tokens)


def _merge_links(links_a: list[dict[str, Any]], links_b: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not links_a:
        return list(links_b)
    if not links_b:
        return list(links_a)
    merged = list(links_a)
    seen = {
        (str(x.get("name", "")).strip(), str(x.get("product_id", "")).strip(), str(x.get("flash_rule", "")).strip())
        for x in merged
    }
    next_seq = len(merged) + 1
    for item in links_b:
        sig = (
            str(item.get("name", "")).strip(),
            str(item.get("product_id", "")).strip(),
            str(item.get("flash_rule", "")).strip(),
        )
        if sig not in seen:
            copied = dict(item)
            if not copied.get("seq"):
                copied["seq"] = next_seq
            next_seq += 1
            merged.append(copied)
            seen.add(sig)
    return merged


def _merge_lucky_bag(bag_a: dict[str, Any], bag_b: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key in ("prize", "condition", "duration", "count"):
        va = str((bag_a or {}).get(key, "") or "").strip()
        vb = str((bag_b or {}).get(key, "") or "").strip()
        if va and vb and va != vb:
            result[key] = f"{va} / {vb}"
        else:
            result[key] = va or vb
    return result


class ScheduleEngine:
    """排班导入、连播合并、扫号红绿灯计算与归档编排引擎。"""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def import_preview_rows(
        self,
        schedule_date: str,
        rows: list[dict[str, Any]],
        archive_root: str | None = None,
        replace_existing_date: bool = False,
    ) -> dict[str, Any]:
        """将预览确认后的排班行批量写入数据库，自动匹配品牌档案、合并连播、重算红绿灯并创建归档目录。"""
        if replace_existing_date:
            self.db.clear_schedules_by_date(schedule_date)

        new_brands_count = 0
        inherited_brands_count = 0
        inserted_ids: list[int] = []

        for row in rows:
            room_name = str(row.get("room_name", "") or "").strip() or "未命名直播间"
            brand_name = str(row.get("brand_name", "") or "").strip() or "未命名品牌"
            start_time, end_time = normalize_start_end(
                str(row.get("start_time", "") or ""),
                str(row.get("end_time", "") or ""),
            )
            anchor_name = str(row.get("anchor_name", "") or "").strip()
            is_mine = int(bool(row.get("is_mine", True)))
            in_group = int(bool(row.get("in_group", False)))

            # 自动匹配【品牌常驻档案库】
            brand_profile, is_new = self.db.ensure_brand_profile(brand_name, default_room=room_name)
            if is_new:
                new_brands_count += 1
            else:
                inherited_brands_count += 1

            seg_label = f"{start_time}-{end_time}" + (f"({anchor_name})" if anchor_name else "")
            sid = self.db.insert_schedule(
                {
                    "schedule_date": schedule_date,
                    "room_name": room_name,
                    "brand_name": brand_name,
                    "start_time": start_time,
                    "end_time": end_time,
                    "anchor_name": anchor_name,
                    "is_mine": is_mine,
                    "in_group": in_group,
                    "send_link_mode": brand_profile["send_link_mode"],
                    "pallet_preset": brand_profile["pallet_preset"],
                    "rebind_high_risk": brand_profile["rebind_high_risk"],
                    "rebind_note": brand_profile["rebind_note"],
                    "merged_count": 1,
                    "merged_detail": seg_label,
                }
            )
            inserted_ids.append(sid)

        stats = self.recalculate_date(schedule_date, archive_root=archive_root)
        stats["inserted_raw_count"] = len(inserted_ids)
        stats["new_brands_count"] = new_brands_count
        stats["inherited_brands_count"] = inherited_brands_count
        return stats

    def recalculate_date(
        self,
        schedule_date: str,
        archive_root: str | None = None,
    ) -> dict[str, Any]:
        """对指定日期依次执行：
        1) 同步品牌常驻档案高危提醒备注；
        2) 同房间同品牌连播合并引擎；
        3) 扫号红绿灯计算引擎；
        4) 为所有 `归我负责` 的场次自动创建/更新本地归档文件夹及双 TXT。
        """
        merged_times = self._run_continuous_merge(schedule_date)
        schedules = self.db.list_schedules(schedule_date)

        # 按直播间分组并按开始分钟数排序，计算扫号红绿灯
        by_room: dict[str, list[dict[str, Any]]] = {}
        for item in schedules:
            by_room.setdefault(item["room_name"], []).append(item)

        red_count = yellow_count = green_count = archived_count = 0
        today_str = datetime.now().strftime("%Y-%m-%d")
        now_minutes = datetime.now().hour * 60 + datetime.now().minute

        for room_name, room_items in by_room.items():
            room_items.sort(key=lambda x: (*interval_to_minutes(x["start_time"], x["end_time"]), x["id"]))
            for idx, curr in enumerate(room_items):
                prev_item = room_items[idx - 1] if idx > 0 else None
                light, reason = self._compute_traffic_light(
                    curr=curr,
                    prev=prev_item,
                    is_today=(schedule_date == today_str),
                    now_minutes=now_minutes,
                )
                curr["traffic_light"] = light
                curr["traffic_reason"] = reason
                if light == "red":
                    red_count += 1
                elif light == "green":
                    green_count += 1
                else:
                    yellow_count += 1

                archive_dir_str = curr.get("archive_dir", "") or ""
                if curr.get("is_mine"):
                    folder = sync_session_archive_files(curr, custom_archive_root=archive_root)
                    if folder is not None:
                        archive_dir_str = str(folder)
                        archived_count += 1

                self.db.update_schedule(
                    curr["id"],
                    {
                        "traffic_light": light,
                        "traffic_reason": reason,
                        "archive_dir": archive_dir_str,
                    },
                )

        return {
            "total_sessions": len(schedules),
            "merged_operations": merged_times,
            "red_count": red_count,
            "yellow_count": yellow_count,
            "green_count": green_count,
            "archived_count": archived_count,
        }

    def _run_continuous_merge(self, schedule_date: str) -> int:
        """同房间同品牌连播合并引擎。

        当同一直播间内相邻（或重叠，间隔 <= 1 分钟，如 11:59->12:00 或 12:00->12:00）的两场排班属于同一品牌时，
        自动合并为一个连播场次，保留最完整的主播接力明细、认领勾选状态以及已录入的链接/福袋/话术。
        """
        schedules = self.db.list_schedules(schedule_date)
        by_room: dict[str, list[dict[str, Any]]] = {}
        for item in schedules:
            by_room.setdefault(item["room_name"], []).append(item)

        merge_ops = 0
        for room_items in by_room.values():
            room_items.sort(key=lambda x: (*interval_to_minutes(x["start_time"], x["end_time"]), x["id"]))
            if len(room_items) < 2:
                continue

            active = room_items[0]
            a_start, a_end = interval_to_minutes(active["start_time"], active["end_time"])

            for nxt in room_items[1:]:
                n_start, n_end = interval_to_minutes(nxt["start_time"], nxt["end_time"])
                same_brand = active["brand_name"].strip().lower() == nxt["brand_name"].strip().lower()
                # 无缝衔接 (n_start == a_end)、重叠 (n_start < a_end)、或 23:59/11:59 1分钟内误差
                is_contiguous = n_start <= (a_end + 1)

                if same_brand and is_contiguous:
                    new_start_min = min(a_start, n_start)
                    new_end_min = max(a_end, n_end)
                    prefer_24 = (active["end_time"] == "24:00" or nxt["end_time"] == "24:00") and new_end_min == 1440
                    new_start_str = minutes_to_time_str(new_start_min, prefer_24_at_midnight=False)
                    new_end_str = "24:00" if prefer_24 else minutes_to_time_str(new_end_min, prefer_24_at_midnight=True)

                    seg_a = active.get("merged_detail") or (
                        f"{active['start_time']}-{active['end_time']}"
                        + (f"({active['anchor_name']})" if active.get("anchor_name") else "")
                    )
                    seg_b = nxt.get("merged_detail") or (
                        f"{nxt['start_time']}-{nxt['end_time']}"
                        + (f"({nxt['anchor_name']})" if nxt.get("anchor_name") else "")
                    )
                    merged_detail = seg_a if seg_b in seg_a else f"{seg_a} + {seg_b}"
                    merged_count = int(active.get("merged_count", 1) or 1) + int(nxt.get("merged_count", 1) or 1)

                    script_a = (active.get("live_script") or "").strip()
                    script_b = (nxt.get("live_script") or "").strip()
                    if script_a and script_b and script_b not in script_a:
                        merged_script = f"{script_a}\n\n---\n\n{script_b}"
                    else:
                        merged_script = script_a or script_b

                    updated_fields = {
                        "start_time": new_start_str,
                        "end_time": new_end_str,
                        "anchor_name": _merge_anchor_names(active.get("anchor_name", ""), nxt.get("anchor_name", "")),
                        "is_mine": int(bool(active.get("is_mine")) or bool(nxt.get("is_mine"))),
                        "in_group": int(bool(active.get("in_group")) or bool(nxt.get("in_group"))),
                        "rebind_high_risk": int(
                            bool(active.get("rebind_high_risk")) or bool(nxt.get("rebind_high_risk"))
                        ),
                        "rebind_done": int(bool(active.get("rebind_done")) and bool(nxt.get("rebind_done"))),
                        "links_checked": int(bool(active.get("links_checked")) or bool(nxt.get("links_checked"))),
                        "merged_count": merged_count,
                        "merged_detail": merged_detail,
                        "links": _merge_links(active.get("links", []), nxt.get("links", [])),
                        "lucky_bag": _merge_lucky_bag(active.get("lucky_bag", {}), nxt.get("lucky_bag", {})),
                        "live_script": merged_script,
                    }
                    self.db.update_schedule(active["id"], updated_fields)
                    self.db.delete_schedule(nxt["id"])
                    active.update(updated_fields)
                    a_start, a_end = new_start_min, new_end_min
                    merge_ops += 1
                else:
                    active = nxt
                    a_start, a_end = n_start, n_end

        return merge_ops

    @staticmethod
    def _compute_traffic_light(
        curr: dict[str, Any],
        prev: dict[str, Any] | None,
        is_today: bool,
        now_minutes: int,
    ) -> tuple[str, str]:
        """计算单场排班的扫号红绿灯状态 `(light, reason)`。"""
        rebind_done = bool(curr.get("rebind_done"))
        in_group = bool(curr.get("in_group"))
        links_checked = bool(curr.get("links_checked"))
        high_risk = bool(curr.get("rebind_high_risk"))
        need_advance_links = "提前" in str(curr.get("send_link_mode", ""))
        is_new_pallet = "新货盘" in str(curr.get("pallet_preset", "")) or "混合" in str(
            curr.get("pallet_preset", "")
        )

        c_start, c_end = interval_to_minutes(curr["start_time"], curr["end_time"])
        red_reasons: list[str] = []
        yellow_reasons: list[str] = []

        if prev is not None:
            _, p_end = interval_to_minutes(prev["start_time"], prev["end_time"])
            diff_brand = prev["brand_name"].strip().lower() != curr["brand_name"].strip().lower()
            gap = c_start - p_end
            if diff_brand and gap < 0 and not rebind_done:
                red_reasons.append(f"与上场[{prev['brand_name']}]时间重叠冲突({prev['end_time']}>{curr['start_time']})")
            elif diff_brand and gap <= 15 and not rebind_done:
                red_reasons.append(f"跨品牌切场仅留 {max(gap, 0)} 分钟缓冲（上场[{prev['brand_name']}] {prev['end_time']} 下播），极易漏扫号/挂错车")

        if high_risk and not rebind_done:
            red_reasons.append("【换绑高危品牌】尚未核验渠道号/授权换绑")

        if is_today and not rebind_done and 0 <= (c_start - now_minutes) <= 30:
            red_reasons.append("距开播不足 30 分钟仍未完成扫号核验")

        if red_reasons:
            return "red", "；".join(red_reasons)

        if not in_group:
            yellow_reasons.append("尚未勾选[已进对接群]")
        if not rebind_done:
            yellow_reasons.append("待开播前扫号/核验账号")
        if (need_advance_links or is_new_pallet) and not links_checked:
            yellow_reasons.append(f"[{curr.get('send_link_mode')} / {curr.get('pallet_preset')}] 待核对链接与改价")

        if yellow_reasons:
            return "yellow", "；".join(yellow_reasons)

        merged_tip = f"（已自动合并同品牌连播 {curr.get('merged_count')} 段）" if int(curr.get("merged_count", 1)) > 1 else ""
        return "green", f"对接群、扫号换绑及链接货盘均已就绪{merged_tip}"
