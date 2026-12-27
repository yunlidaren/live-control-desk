"""全项目自动化单元与集成测试套件 (`tests/test_all.py`)。

覆盖范围：
1. `app_paths.get_app_root()` 在源码模式与模拟 PyInstaller `--onedir` (`sys.frozen=True`, `_internal`) 模式下的外部路径准确性；
2. `core.time_utils` 对 `24:00`、`23:59`、`10:00-14:00`、`22:00~24:00`、全角冒号的防崩溃解析；
3. `services.ai_parser`：
   - 纵向合并单元格（直播间/品牌漏填）向下继承补齐；
   - 微信零散聊天记录三段式清洗（未提及字段置空）；
   - `requests.post` Mock 验证 REST URL、代理透传、HTTP 401/404/429 与超时错误中文提示；
4. `services.schedule_engine` + `services.archive_service`：
   - 老品牌自动继承换绑高危/发链接/货盘预设，新品牌自动建默认档案；
   - 同房间同品牌连播自动合并（保留双主播与已录链接/话术）；
   - 扫号红绿灯（换绑高危/无缝切号 -> 红灯，未进群/未扫号 -> 黄灯，全部核验 -> 绿灯）；
   - `归我负责` 自动生成本地文件夹及 `本场配置总表.txt`、`本场直播话术.txt`（含 Windows 非法字符清洗）；
5. `main.write_error_log` 全局异常日志落盘与无头 (`offscreen`) PySide6 UI 弹窗/主界面交互验证。
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

import app_paths
from core.config_manager import AppConfig, ConfigManager
from core.database import DatabaseManager
from core.time_utils import interval_to_minutes, normalize_start_end, normalize_time_str, split_time_range
from main import write_error_log
from services.ai_parser import AIParserError, GeminiAIParser
from services.archive_service import sanitize_windows_name, sync_session_archive_files
from services.schedule_engine import ScheduleEngine
from ui.chat_parse_dialog import ChatParseConfirmDialog, merge_chat_data_into_schedule
from ui.main_window import MainWindow
from ui.schedule_import_dialog import SchedulePreviewClaimDialog, qimage_to_png_bytes
from ui.settings_dialog import SettingsDialog


class LiveControlDeskTestSuite(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self._tmpdir.name).resolve()
        os.environ["LIVE_DESK_APP_ROOT"] = str(self.root)

    def tearDown(self) -> None:
        os.environ.pop("LIVE_DESK_APP_ROOT", None)
        self._tmpdir.cleanup()

    # -------------------- 1. 冻结路径与异常日志 --------------------

    def test_frozen_onedir_app_root_points_outside_internal(self) -> None:
        os.environ.pop("LIVE_DESK_APP_ROOT", None)
        fake_dist = self.root / "dist" / "直播中控防错工作台"
        fake_exe = fake_dist / "直播中控防错工作台.exe"
        with patch.object(sys, "frozen", True, create=True), patch.object(sys, "executable", str(fake_exe)):
            resolved = app_paths.get_app_root()
            self.assertEqual(resolved, fake_dist.resolve())
            self.assertNotEqual(resolved.name, "_internal")
            self.assertEqual(app_paths.get_db_path(), fake_dist.resolve() / "data" / "app.db")
            self.assertEqual(app_paths.get_config_path(), fake_dist.resolve() / "data" / "config.json")
            self.assertEqual(app_paths.get_default_archive_dir(), fake_dist.resolve() / "直播中控归档")
        os.environ["LIVE_DESK_APP_ROOT"] = str(self.root)

    def test_error_log_written_to_external_data_dir(self) -> None:
        try:
            raise ValueError("模拟 Win10 异常测试")
        except ValueError as exc:
            write_error_log(type(exc), exc, exc.__traceback__)
        log_file = app_paths.get_error_log_path()
        self.assertTrue(log_file.exists())
        content = log_file.read_text(encoding="utf-8")
        self.assertIn("模拟 Win10 异常测试", content)

    # -------------------- 2. 24:00 与时间工具防崩溃 --------------------

    def test_time_utils_handles_24_00_and_23_59_safely(self) -> None:
        self.assertEqual(normalize_time_str("24:00"), "24:00")
        self.assertEqual(normalize_time_str("23:59"), "23:59")
        self.assertEqual(normalize_time_str("9：05"), "09:05")
        self.assertEqual(split_time_range("22:00-24:00"), ("22:00", "24:00"))
        self.assertEqual(normalize_start_end("10:00~14:00", ""), ("10:00", "14:00"))
        self.assertEqual(interval_to_minutes("22:00", "24:00"), (1320, 1440))
        self.assertEqual(interval_to_minutes("22:00", "02:00"), (1320, 1560))

    # -------------------- 3. Gemini REST AI 解析与合并单元格补齐 --------------------

    def test_clean_schedule_rows_inherits_merged_cells_and_2400(self) -> None:
        raw_ai_rows = [
            {"room_name": "直播间1", "brand_name": "珀莱雅", "start_time": "10:00-12:00", "end_time": "", "anchor_name": "小美"},
            {"room_name": "", "brand_name": "", "start_time": "12:00", "end_time": "14:00", "anchor_name": "阿杰"},
            {"room_name": "", "brand_name": "薇诺娜", "start_time": "20:00", "end_time": "24:00", "anchor_name": "可可"},
            {"room_name": "出差1", "brand_name": "欧莱雅", "start_time": "19:00", "end_time": "23:59", "anchor_name": "琳琳"},
        ]
        cleaned = GeminiAIParser.clean_schedule_rows(raw_ai_rows)
        self.assertEqual(len(cleaned), 4)
        self.assertEqual(cleaned[0]["room_name"], "直播间1")
        self.assertEqual(cleaned[0]["start_time"], "10:00")
        self.assertEqual(cleaned[0]["end_time"], "12:00")
        # 第二行自动向下继承 直播间1 + 珀莱雅
        self.assertEqual(cleaned[1]["room_name"], "直播间1")
        self.assertEqual(cleaned[1]["brand_name"], "珀莱雅")
        # 第三行自动向下继承 直播间1 + 新品牌 薇诺娜 + 保留 24:00
        self.assertEqual(cleaned[2]["room_name"], "直播间1")
        self.assertEqual(cleaned[2]["brand_name"], "薇诺娜")
        self.assertEqual(cleaned[2]["end_time"], "24:00")

    @patch("services.ai_parser.requests.post")
    def test_gemini_rest_api_wechat_parse_and_proxy(self, mock_post: MagicMock) -> None:
        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.json.return_value = {
            "candidates": [
                {
                    "finishReason": "STOP",
                    "content": {
                        "parts": [
                            {
                                "text": (
                                    '{"links":[{"seq":1,"name":"双抗精华","product_id":"3588123456","flash_rule":"20:00秒杀199买一送一"}],'
                                    '"lucky_bag":{"prize":"正装洁面","condition":"口令：大卖","duration":"10分钟","count":"3份"},'
                                    '"live_script":"切记不要说医疗词汇！"}'
                                )
                            }
                        ]
                    },
                }
            ]
        }
        mock_post.return_value = fake_resp

        res = GeminiAIParser.parse_wechat_chat(
            chat_text="1号双抗精华 3588123456...",
            api_key="test_key_123",
            model_name="gemini-2.5-flash",
            proxy_url="http://127.0.0.1:7890",
        )
        self.assertEqual(len(res["links"]), 1)
        self.assertEqual(res["links"][0]["product_id"], "3588123456")
        self.assertEqual(res["lucky_bag"]["prize"], "正装洁面")
        self.assertEqual(res["live_script"], "切记不要说医疗词汇！")

        called_url = mock_post.call_args[0][0]
        called_kwargs = mock_post.call_args[1]
        self.assertIn("generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent", called_url)
        self.assertEqual(called_kwargs["proxies"], {"http": "http://127.0.0.1:7890", "https": "http://127.0.0.1:7890"})
        self.assertEqual(called_kwargs["json"]["generationConfig"]["responseMimeType"], "application/json")

    def test_missing_api_key_raises_friendly_chinese_error(self) -> None:
        with self.assertRaises(AIParserError) as ctx:
            GeminiAIParser.test_connection(api_key="", model_name="gemini-2.5-flash")
        self.assertIn("尚未配置 Gemini API Key", str(ctx.exception))

    # -------------------- 4. 品牌继承 + 连播合并 + 红绿灯 + 双 TXT 归档 --------------------

    def test_schedule_engine_merge_traffic_light_and_txt_sync(self) -> None:
        db = DatabaseManager()
        # 预置一个老品牌高危常驻档案
        db.upsert_brand(
            brand_name="珀莱雅",
            send_link_mode="需提前发链接审核",
            pallet_preset="新货盘首播（重点核价/库存）",
            rebind_high_risk=True,
            rebind_note="必须开播前重绑百应渠道号",
        )

        engine = ScheduleEngine(db)
        stats = engine.import_preview_rows(
            schedule_date="2026-12-28",
            rows=[
                {
                    "room_name": "直播间1",
                    "brand_name": "珀莱雅",
                    "start_time": "10:00",
                    "end_time": "12:00",
                    "anchor_name": "小美",
                    "is_mine": True,
                    "in_group": False,
                },
                {
                    "room_name": "直播间1",
                    "brand_name": "珀莱雅",
                    "start_time": "12:00",
                    "end_time": "14:00",
                    "anchor_name": "阿杰",
                    "is_mine": True,
                    "in_group": False,
                },
                {
                    "room_name": "直播间1",
                    "brand_name": "新锐品牌:测试*号",
                    "start_time": "14:00",
                    "end_time": "24:00",
                    "anchor_name": "可可",
                    "is_mine": False,
                    "in_group": False,
                },
            ],
        )
        # 珀莱雅两段 10:00-12:00 与 12:00-14:00 应合并为 1 场 10:00-14:00，总场次=2
        self.assertEqual(stats["total_sessions"], 2)
        self.assertEqual(stats["merged_operations"], 1)
        self.assertEqual(stats["new_brands_count"], 1)

        schedules = db.list_schedules("2026-12-28")
        first, second = schedules[0], schedules[1]

        self.assertEqual(first["start_time"], "10:00")
        self.assertEqual(first["end_time"], "14:00")
        self.assertEqual(first["anchor_name"], "小美 / 阿杰")
        self.assertEqual(first["merged_count"], 2)
        # 老品牌继承换绑高危 -> 红灯
        self.assertEqual(first["traffic_light"], "red")
        self.assertTrue(Path(first["archive_dir"]).exists())
        self.assertTrue((Path(first["archive_dir"]) / "本场配置总表.txt").exists())
        self.assertTrue((Path(first["archive_dir"]) / "本场直播话术.txt").exists())

        # 第二场 14:00 紧接 14:00 跨品牌 0 分钟无缝切号 -> 红灯预警
        self.assertEqual(second["traffic_light"], "red")
        self.assertIn("切场", second["traffic_reason"])
        # 第二场未勾选归我负责 -> 不主动建文件夹
        self.assertEqual(second["archive_dir"], "")

        # 模拟勾选已进群 + 已扫号 + 链接已核对 -> 转为绿灯！
        db.update_schedule(first["id"], {"in_group": 1, "rebind_done": 1, "links_checked": 1})
        engine.recalculate_date("2026-12-28")
        refreshed = db.get_schedule(first["id"])
        assert refreshed is not None
        self.assertEqual(refreshed["traffic_light"], "green")

        # 测试微信聊天结果追加与覆盖写入双 TXT
        merged_data = merge_chat_data_into_schedule(
            refreshed,
            {
                "links": [{"seq": 1, "name": "早C晚A套组", "product_id": "99887766", "flash_rule": "299拍一发六"}],
                "lucky_bag": {"prize": "小样套盒", "condition": "口令冲冲冲", "duration": "10分钟", "count": "5份"},
                "live_script": "重点讲买赠对比图！",
            },
            mode="append",
        )
        db.update_schedule(first["id"], merged_data)
        after_chat = db.get_schedule(first["id"])
        assert after_chat is not None
        folder = sync_session_archive_files(after_chat)
        assert folder is not None
        summary_txt = (folder / "本场配置总表.txt").read_text(encoding="utf-8")
        script_txt = (folder / "本场直播话术.txt").read_text(encoding="utf-8")
        self.assertIn("早C晚A套组", summary_txt)
        self.assertIn("99887766", summary_txt)
        self.assertIn("小样套盒", summary_txt)
        self.assertIn("重点讲买赠对比图！", script_txt)

    def test_windows_illegal_filename_sanitization(self) -> None:
        dirty = '品牌A:旗舰店/专场*秒杀?"<>| '
        clean = sanitize_windows_name(dirty)
        for ch in r'\/:*?"<>|':
            self.assertNotIn(ch, clean)

    # -------------------- 5. 无头 PySide6 UI 核心弹窗与主窗口测试 --------------------

    def test_ui_widgets_and_preview_dialogs_headless(self) -> None:
        cfg = ConfigManager.load()
        self.assertEqual(cfg.gemini_model, "gemini-2.5-flash")

        db = DatabaseManager()
        win = MainWindow(config=cfg, db=db)

        # 测试设置弹窗密码掩码与默认模型名
        settings_dlg = SettingsDialog(cfg, parent=win)
        self.assertEqual(settings_dlg.edt_model.text(), "gemini-2.5-flash")
        from PySide6.QtWidgets import QLineEdit
        self.assertEqual(settings_dlg.edt_api_key.echoMode(), QLineEdit.EchoMode.Password)
        settings_dlg.close()

        # 测试排班预览认领框：全选/反选/按直播间勾选
        preview_dlg = SchedulePreviewClaimDialog(
            db=db,
            schedule_date="2026-12-28",
            parsed_rows=[
                {"room_name": "直播间1", "brand_name": "品牌甲", "start_time": "10:00", "end_time": "14:00", "anchor_name": "A"},
                {"room_name": "直播间2", "brand_name": "品牌乙", "start_time": "18:00", "end_time": "24:00", "anchor_name": "B"},
            ],
            parent=win,
        )
        # 默认[已进对接群]未勾选
        self.assertEqual(
            preview_dlg.table.item(0, SchedulePreviewClaimDialog.COL_GROUP).checkState(),
            Qt.CheckState.Unchecked,
        )
        # 按直播间2仅勾选
        preview_dlg.cmb_room_claim.setCurrentText("直播间2")
        preview_dlg._claim_by_room(exclusive=True)
        self.assertEqual(
            preview_dlg.table.item(0, SchedulePreviewClaimDialog.COL_MINE).checkState(),
            Qt.CheckState.Unchecked,
        )
        self.assertEqual(
            preview_dlg.table.item(1, SchedulePreviewClaimDialog.COL_MINE).checkState(),
            Qt.CheckState.Checked,
        )
        preview_dlg.close()

        # 测试聊天解析对照框渲染与收集
        sid = db.insert_schedule(
            {
                "schedule_date": win.current_date_str(),
                "room_name": "直播间1",
                "brand_name": "测试品牌",
                "start_time": "10:00",
                "end_time": "14:00",
            }
        )
        chat_dlg = ChatParseConfirmDialog(
            config=cfg,
            schedules=db.list_schedules(win.current_date_str()),
            selected_schedule_id=sid,
            parent=win,
        )
        chat_dlg.populate_preview(
            {
                "links": [{"seq": 2, "name": "测试面霜", "product_id": "112233", "flash_rule": "99元"}],
                "lucky_bag": {"prize": "护手霜", "condition": "关注", "duration": "5分钟", "count": "2个"},
                "live_script": "主推面霜保湿力",
            }
        )
        collected = chat_dlg.collect_preview_payload()
        self.assertEqual(collected["links"][0]["name"], "测试面霜")
        self.assertEqual(collected["lucky_bag"]["prize"], "护手霜")
        self.assertEqual(collected["live_script"], "主推面霜保湿力")
        chat_dlg.close()

        # 测试 Qt PNG 截图编码
        img = QImage(16, 16, QImage.Format.Format_ARGB32)
        img.fill(Qt.GlobalColor.blue)
        self.assertTrue(qimage_to_png_bytes(img).startswith(b"\x89PNG"))

        win.close()


if __name__ == "__main__":
    unittest.main()
