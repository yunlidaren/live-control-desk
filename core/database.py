"""SQLite 数据库管理层 (`./data/app.db`)。

包含两张核心业务表：
1. `brands`：【品牌常驻档案库】（发链接预设、新老货盘预设、换绑高危配置与防错叮嘱）
2. `schedules`：【每日直播排班与本场中控配置表】（排班信息、认领状态、对接群状态、扫号红绿灯、连播合并、商品链接/福袋/直播话术 JSON 与本地归档路径）
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from app_paths import get_db_path

SEND_LINK_OPTIONS = [
    "需提前发链接审核",
    "开播前群内直发链接",
    "商家后台自挂免发",
]

PALLET_PRESET_OPTIONS = [
    "老货盘复用",
    "新货盘首播（重点核价/库存）",
    "新老混合货盘（重点查改价）",
]


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class DatabaseManager:
    """轻量级 SQLite 数据访问对象（自动建表、WAL 模式、外层 data 目录持久化）。"""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else get_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS brands (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    brand_name TEXT NOT NULL UNIQUE,
                    send_link_mode TEXT NOT NULL DEFAULT '需提前发链接审核',
                    pallet_preset TEXT NOT NULL DEFAULT '老货盘复用',
                    rebind_high_risk INTEGER NOT NULL DEFAULT 0,
                    rebind_note TEXT NOT NULL DEFAULT '',
                    default_room TEXT NOT NULL DEFAULT '',
                    default_flash_note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS schedules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    schedule_date TEXT NOT NULL,
                    room_name TEXT NOT NULL,
                    brand_name TEXT NOT NULL,
                    start_time TEXT NOT NULL,
                    end_time TEXT NOT NULL,
                    anchor_name TEXT NOT NULL DEFAULT '',
                    is_mine INTEGER NOT NULL DEFAULT 1,
                    in_group INTEGER NOT NULL DEFAULT 0,
                    send_link_mode TEXT NOT NULL DEFAULT '需提前发链接审核',
                    pallet_preset TEXT NOT NULL DEFAULT '老货盘复用',
                    rebind_high_risk INTEGER NOT NULL DEFAULT 0,
                    rebind_note TEXT NOT NULL DEFAULT '',
                    rebind_done INTEGER NOT NULL DEFAULT 0,
                    links_checked INTEGER NOT NULL DEFAULT 0,
                    traffic_light TEXT NOT NULL DEFAULT 'yellow',
                    traffic_reason TEXT NOT NULL DEFAULT '',
                    merged_count INTEGER NOT NULL DEFAULT 1,
                    merged_detail TEXT NOT NULL DEFAULT '',
                    links_json TEXT NOT NULL DEFAULT '[]',
                    lucky_bag_json TEXT NOT NULL DEFAULT '{}',
                    live_script TEXT NOT NULL DEFAULT '',
                    archive_dir TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_schedules_date_room
                ON schedules(schedule_date, room_name, start_time);
                """
            )

    # -------------------- 品牌常驻档案库 CRUD --------------------

    def list_brands(self, keyword: str = "") -> list[dict[str, Any]]:
        kw = (keyword or "").strip()
        with self.connect() as conn:
            if kw:
                rows = conn.execute(
                    "SELECT * FROM brands WHERE brand_name LIKE ? OR rebind_note LIKE ? ORDER BY rebind_high_risk DESC, brand_name ASC",
                    (f"%{kw}%", f"%{kw}%"),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM brands ORDER BY rebind_high_risk DESC, brand_name ASC"
                ).fetchall()
        return [dict(r) for r in rows]

    def get_brand_by_name(self, brand_name: str) -> dict[str, Any] | None:
        name = (brand_name or "").strip()
        if not name:
            return None
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM brands WHERE brand_name = ?",
                (name,),
            ).fetchone()
        return dict(row) if row else None

    def upsert_brand(
        self,
        brand_name: str,
        send_link_mode: str = SEND_LINK_OPTIONS[0],
        pallet_preset: str = PALLET_PRESET_OPTIONS[0],
        rebind_high_risk: bool | int = 0,
        rebind_note: str = "",
        default_room: str = "",
        default_flash_note: str = "",
    ) -> dict[str, Any]:
        name = (brand_name or "").strip()
        if not name:
            raise ValueError("品牌名称不能为空")
        now = _now_str()
        existing = self.get_brand_by_name(name)
        with self.connect() as conn:
            if existing:
                conn.execute(
                    """
                    UPDATE brands
                    SET send_link_mode = ?,
                        pallet_preset = ?,
                        rebind_high_risk = ?,
                        rebind_note = ?,
                        default_room = ?,
                        default_flash_note = ?,
                        updated_at = ?
                    WHERE brand_name = ?
                    """,
                    (
                        send_link_mode,
                        pallet_preset,
                        int(bool(rebind_high_risk)),
                        rebind_note.strip(),
                        default_room.strip(),
                        default_flash_note.strip(),
                        now,
                        name,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO brands (
                        brand_name, send_link_mode, pallet_preset, rebind_high_risk,
                        rebind_note, default_room, default_flash_note, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        name,
                        send_link_mode,
                        pallet_preset,
                        int(bool(rebind_high_risk)),
                        rebind_note.strip(),
                        default_room.strip(),
                        default_flash_note.strip(),
                        now,
                        now,
                    ),
                )
        result = self.get_brand_by_name(name)
        assert result is not None
        return result

    def ensure_brand_profile(self, brand_name: str, default_room: str = "") -> tuple[dict[str, Any], bool]:
        """查找品牌常驻档案；若不存在则自动创建默认档案。返回 `(brand_dict, is_newly_created)`。"""
        name = (brand_name or "").strip() or "未命名品牌"
        existing = self.get_brand_by_name(name)
        if existing:
            return existing, False
        created = self.upsert_brand(
            brand_name=name,
            send_link_mode=SEND_LINK_OPTIONS[0],
            pallet_preset=PALLET_PRESET_OPTIONS[0],
            rebind_high_risk=0,
            rebind_note="",
            default_room=default_room,
            default_flash_note="",
        )
        return created, True

    def delete_brand(self, brand_id: int) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM brands WHERE id = ?", (brand_id,))

    # -------------------- 每日排班与场次配置 CRUD --------------------

    @staticmethod
    def _deserialize_schedule(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        item = dict(row)
        try:
            links = json.loads(item.get("links_json") or "[]")
            item["links"] = links if isinstance(links, list) else []
        except Exception:
            item["links"] = []
        try:
            bag = json.loads(item.get("lucky_bag_json") or "{}")
            item["lucky_bag"] = bag if isinstance(bag, dict) else {}
        except Exception:
            item["lucky_bag"] = {}
        return item

    def list_schedules(
        self,
        schedule_date: str,
        only_mine: bool = False,
        room_filter: str = "",
    ) -> list[dict[str, Any]]:
        clauses = ["schedule_date = ?"]
        params: list[Any] = [schedule_date]
        if only_mine:
            clauses.append("is_mine = 1")
        if room_filter and room_filter != "全部直播间":
            clauses.append("room_name = ?")
            params.append(room_filter)
        where_sql = " AND ".join(clauses)
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM schedules WHERE {where_sql} ORDER BY room_name ASC, start_time ASC, id ASC",
                params,
            ).fetchall()
        return [self._deserialize_schedule(r) for r in rows]

    def get_schedule(self, schedule_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM schedules WHERE id = ?",
                (schedule_id,),
            ).fetchone()
        return self._deserialize_schedule(row) if row else None

    def insert_schedule(self, data: dict[str, Any]) -> int:
        now = _now_str()
        links_json = (
            json.dumps(data["links"], ensure_ascii=False)
            if "links" in data
            else str(data.get("links_json", "[]") or "[]")
        )
        lucky_bag_json = (
            json.dumps(data["lucky_bag"], ensure_ascii=False)
            if "lucky_bag" in data
            else str(data.get("lucky_bag_json", "{}") or "{}")
        )
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO schedules (
                    schedule_date, room_name, brand_name, start_time, end_time, anchor_name,
                    is_mine, in_group, send_link_mode, pallet_preset, rebind_high_risk, rebind_note,
                    rebind_done, links_checked, traffic_light, traffic_reason,
                    merged_count, merged_detail, links_json, lucky_bag_json, live_script,
                    archive_dir, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(data["schedule_date"]).strip(),
                    str(data["room_name"]).strip(),
                    str(data["brand_name"]).strip(),
                    str(data["start_time"]).strip(),
                    str(data["end_time"]).strip(),
                    str(data.get("anchor_name", "") or "").strip(),
                    int(bool(data.get("is_mine", 1))),
                    int(bool(data.get("in_group", 0))),
                    str(data.get("send_link_mode", SEND_LINK_OPTIONS[0]) or SEND_LINK_OPTIONS[0]),
                    str(data.get("pallet_preset", PALLET_PRESET_OPTIONS[0]) or PALLET_PRESET_OPTIONS[0]),
                    int(bool(data.get("rebind_high_risk", 0))),
                    str(data.get("rebind_note", "") or ""),
                    int(bool(data.get("rebind_done", 0))),
                    int(bool(data.get("links_checked", 0))),
                    str(data.get("traffic_light", "yellow") or "yellow"),
                    str(data.get("traffic_reason", "") or ""),
                    int(data.get("merged_count", 1) or 1),
                    str(data.get("merged_detail", "") or ""),
                    links_json,
                    lucky_bag_json,
                    str(data.get("live_script", "") or ""),
                    str(data.get("archive_dir", "") or ""),
                    now,
                    now,
                ),
            )
            return int(cur.lastrowid)

    def update_schedule(self, schedule_id: int, fields: dict[str, Any]) -> None:
        if not fields:
            return
        payload = dict(fields)
        if "links" in payload:
            payload["links_json"] = json.dumps(payload.pop("links"), ensure_ascii=False)
        if "lucky_bag" in payload:
            payload["lucky_bag_json"] = json.dumps(payload.pop("lucky_bag"), ensure_ascii=False)
        payload["updated_at"] = _now_str()

        allowed = {
            "schedule_date",
            "room_name",
            "brand_name",
            "start_time",
            "end_time",
            "anchor_name",
            "is_mine",
            "in_group",
            "send_link_mode",
            "pallet_preset",
            "rebind_high_risk",
            "rebind_note",
            "rebind_done",
            "links_checked",
            "traffic_light",
            "traffic_reason",
            "merged_count",
            "merged_detail",
            "links_json",
            "lucky_bag_json",
            "live_script",
            "archive_dir",
            "updated_at",
        }
        assignments = []
        values: list[Any] = []
        for k, v in payload.items():
            if k in allowed:
                assignments.append(f"{k} = ?")
                if k in {"is_mine", "in_group", "rebind_high_risk", "rebind_done", "links_checked"}:
                    values.append(int(bool(v)))
                else:
                    values.append(v)
        if not assignments:
            return
        values.append(schedule_id)
        sql = f"UPDATE schedules SET {', '.join(assignments)} WHERE id = ?"
        with self.connect() as conn:
            conn.execute(sql, values)

    def delete_schedule(self, schedule_id: int) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM schedules WHERE id = ?", (schedule_id,))

    def clear_schedules_by_date(self, schedule_date: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM schedules WHERE schedule_date = ?", (schedule_date,))
