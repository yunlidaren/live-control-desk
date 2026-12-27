"""主界面工作台 (`ui/main_window.py`)。

整合：
- 顶部日期切换、直播间筛选、`仅看归我负责` 过滤
- `[📸 AI 导入排班图]`、`[💬 AI 解析聊天文本]`、`[+ 手动新增排班]`、`[📦 品牌常驻档案库]`、`[⚙️ 设置]`
- 实时扫号红绿灯统计看板（红灯高危 / 黄灯待办 / 绿灯就绪）与离线/AI 模式指示
- 左侧排班总览列表 + 右侧单场中控防错核验与【链接与秒杀】【福袋规则】【直播话术】编辑面板
- 每次修改或确认填入后，立即同步写入本地归档文件夹下的 `本场配置总表.txt` 与 `本场直播话术.txt`
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QDate, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app_paths import resolve_archive_root
from core.config_manager import AppConfig, ConfigManager
from core.database import PALLET_PRESET_OPTIONS, SEND_LINK_OPTIONS, DatabaseManager
from core.time_utils import normalize_time_str
from services.archive_service import sync_session_archive_files
from services.schedule_engine import ScheduleEngine
from ui.brand_dialog import BrandArchiveDialog, ManualScheduleDialog
from ui.chat_parse_dialog import ChatParseConfirmDialog, merge_chat_data_into_schedule
from ui.schedule_import_dialog import ScheduleImageImportDialog
from ui.settings_dialog import SettingsDialog


class MainWindow(QMainWindow):
    """直播中控防错工作台主窗口。"""

    def __init__(
        self,
        config: AppConfig | None = None,
        db: DatabaseManager | None = None,
    ) -> None:
        super().__init__()
        self.config = config or ConfigManager.load()
        self.db = db or DatabaseManager()
        self.engine = ScheduleEngine(self.db)

        self._schedules: list[dict[str, Any]] = []
        self._current_schedule_id: int | None = None
        self._loading_detail = False

        self.setWindowTitle("直播中控防错工作台 v2.0（排班防呆 · 扫号红绿灯 · Gemini AI 赋能）")
        self.resize(1360, 820)

        self._build_ui()
        self.refresh_all()

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        # ==================== 1. 顶部操作工具栏 ====================
        top_bar = QHBoxLayout()
        top_bar.setSpacing(8)

        btn_prev_day = QPushButton("◀ 前一天")
        btn_prev_day.clicked.connect(lambda: self._shift_date(-1))
        self.date_picker = QDateEdit()
        self.date_picker.setCalendarPopup(True)
        self.date_picker.setDisplayFormat("yyyy-MM-dd")
        self.date_picker.setDate(QDate.currentDate())
        self.date_picker.dateChanged.connect(lambda _d: self.refresh_all())

        btn_today = QPushButton("今天")
        btn_today.clicked.connect(lambda: self.date_picker.setDate(QDate.currentDate()))
        btn_tomorrow = QPushButton("明天")
        btn_tomorrow.clicked.connect(lambda: self.date_picker.setDate(QDate.currentDate().addDays(1)))
        btn_next_day = QPushButton("后一天 ▶")
        btn_next_day.clicked.connect(lambda: self._shift_date(1))

        top_bar.addWidget(btn_prev_day)
        top_bar.addWidget(self.date_picker)
        top_bar.addWidget(btn_today)
        top_bar.addWidget(btn_tomorrow)
        top_bar.addWidget(btn_next_day)
        top_bar.addSpacing(8)

        self.cmb_room_filter = QComboBox()
        self.cmb_room_filter.setMinimumWidth(120)
        self.cmb_room_filter.addItem("全部直播间")
        self.cmb_room_filter.currentTextChanged.connect(lambda _t: self._reload_schedule_table())
        top_bar.addWidget(self.cmb_room_filter)

        self.chk_only_mine = QCheckBox("仅看归我负责")
        self.chk_only_mine.setChecked(self.config.only_show_mine)
        self.chk_only_mine.toggled.connect(self._on_toggle_only_mine)
        top_bar.addWidget(self.chk_only_mine)

        top_bar.addStretch()

        self.btn_ai_schedule = QPushButton("📸 AI 导入排班图")
        self.btn_ai_schedule.setProperty("role", "ai")
        self.btn_ai_schedule.clicked.connect(self.open_ai_schedule_import)

        self.btn_ai_chat = QPushButton("💬 AI 解析聊天文本")
        self.btn_ai_chat.setProperty("role", "ai")
        self.btn_ai_chat.clicked.connect(lambda: self.open_ai_chat_parse(self._current_schedule_id))

        self.btn_manual_add = QPushButton("+ 手动新增排班")
        self.btn_manual_add.setProperty("role", "primary")
        self.btn_manual_add.clicked.connect(self.open_manual_add_schedule)

        self.btn_brands = QPushButton("📦 品牌常驻档案库")
        self.btn_brands.clicked.connect(self.open_brand_archive)

        self.btn_open_root_archive = QPushButton("📂 归档总目录")
        self.btn_open_root_archive.clicked.connect(self.open_root_archive_folder)

        self.btn_settings = QPushButton("⚙️ 设置")
        self.btn_settings.clicked.connect(self.open_settings)

        for b in (
            self.btn_ai_schedule,
            self.btn_ai_chat,
            self.btn_manual_add,
            self.btn_brands,
            self.btn_open_root_archive,
            self.btn_settings,
        ):
            top_bar.addWidget(b)

        root.addLayout(top_bar)

        # ==================== 2. 红绿灯防错状态看板条 ====================
        status_frame = QFrame()
        status_frame.setStyleSheet(
            "QFrame { background-color: #FFFFFF; border: 1px solid #DCE3EE; border-radius: 8px; padding: 4px 10px; }"
        )
        status_bar = QHBoxLayout(status_frame)
        status_bar.setContentsMargins(10, 6, 10, 6)

        self.lbl_stat_total = QLabel("当日总排班：0 场")
        self.lbl_stat_total.setStyleSheet("font-weight: bold; color: #0F172A; border: none;")
        self.lbl_stat_red = QLabel("🔴 红灯高危：0")
        self.lbl_stat_red.setStyleSheet("font-weight: bold; color: #DC2626; border: none;")
        self.lbl_stat_yellow = QLabel("🟡 黄灯待办：0")
        self.lbl_stat_yellow.setStyleSheet("font-weight: bold; color: #D97706; border: none;")
        self.lbl_stat_green = QLabel("🟢 绿灯就绪：0")
        self.lbl_stat_green.setStyleSheet("font-weight: bold; color: #16A34A; border: none;")

        btn_recalc = QPushButton("🔄 重算红绿灯 & 连播合并")
        btn_recalc.clicked.connect(self._manual_recalculate)

        self.lbl_ai_status = QLabel("")
        self.lbl_ai_status.setStyleSheet("color: #475569; font-size: 12px; border: none;")

        status_bar.addWidget(self.lbl_stat_total)
        status_bar.addSpacing(14)
        status_bar.addWidget(self.lbl_stat_red)
        status_bar.addSpacing(14)
        status_bar.addWidget(self.lbl_stat_yellow)
        status_bar.addSpacing(14)
        status_bar.addWidget(self.lbl_stat_green)
        status_bar.addSpacing(16)
        status_bar.addWidget(btn_recalc)
        status_bar.addStretch()
        status_bar.addWidget(self.lbl_ai_status)
        root.addWidget(status_frame)

        # ==================== 3. 主工作区左右分栏 ====================
        splitter = QSplitter(Qt.Orientation.Horizontal)

        # --- 左侧：当日排班任务列表 ---
        left_group = QGroupBox("📋 排班场次与扫号红绿灯总览")
        left_layout = QVBoxLayout(left_group)
        left_layout.setContentsMargins(8, 12, 8, 8)

        self.tbl_schedules = QTableWidget(0, 7)
        self.tbl_schedules.setHorizontalHeaderLabels(
            ["扫号灯", "时段", "直播间", "品牌（高危/连播）", "主播", "归我", "进群/扫号"]
        )
        self.tbl_schedules.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.tbl_schedules.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.tbl_schedules.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl_schedules.setAlternatingRowColors(True)
        sh = self.tbl_schedules.horizontalHeader()
        sh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        sh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        sh.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        sh.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        sh.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        sh.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        sh.setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        self.tbl_schedules.itemSelectionChanged.connect(self._on_schedule_selected)
        left_layout.addWidget(self.tbl_schedules, 1)
        splitter.addWidget(left_group)

        # --- 右侧：单场中控配置与防错详情卡片 ---
        self.right_group = QGroupBox("🛠️ 本场中控防错核验与执行卡片")
        right_layout = QVBoxLayout(self.right_group)
        right_layout.setContentsMargins(12, 14, 12, 10)
        right_layout.setSpacing(8)

        # 扫号红绿灯诊断横幅
        self.lbl_light_banner = QLabel("请在左侧选择一场排班，或点击顶部【📸 AI 导入排班图】/【+ 手动新增排班】")
        self.lbl_light_banner.setWordWrap(True)
        self.lbl_light_banner.setStyleSheet(
            "background-color: #F1F5F9; color: #334155; border: 1px solid #CBD5E1; "
            "border-radius: 6px; padding: 8px 12px; font-weight: bold;"
        )
        right_layout.addWidget(self.lbl_light_banner)

        # 快捷勾选防错核验栏 + 快捷动作
        check_bar = QHBoxLayout()
        self.chk_detail_mine = QCheckBox("✓ 归我负责")
        self.chk_detail_group = QCheckBox("✓ 已进对接群")
        self.chk_detail_rebind = QCheckBox("✓ 已完成扫号/换绑核验")
        self.chk_detail_links_ok = QCheckBox("✓ 链接与改价已核对")

        for chk in (
            self.chk_detail_mine,
            self.chk_detail_group,
            self.chk_detail_rebind,
            self.chk_detail_links_ok,
        ):
            chk.setStyleSheet("font-weight: bold;")
            chk.toggled.connect(self._on_quick_check_toggled)
            check_bar.addWidget(chk)

        check_bar.addStretch()
        self.btn_card_ai_chat = QPushButton("✨ AI 解析微信记录填入本场")
        self.btn_card_ai_chat.setProperty("role", "ai")
        self.btn_card_ai_chat.clicked.connect(lambda: self.open_ai_chat_parse(self._current_schedule_id))
        self.btn_open_session_dir = QPushButton("📂 打开本场文件夹")
        self.btn_open_session_dir.clicked.connect(self.open_current_session_folder)
        self.btn_delete_session = QPushButton("🗑 删除本场")
        self.btn_delete_session.setProperty("role", "danger")
        self.btn_delete_session.clicked.connect(self.delete_current_schedule)

        check_bar.addWidget(self.btn_card_ai_chat)
        check_bar.addWidget(self.btn_open_session_dir)
        check_bar.addWidget(self.btn_delete_session)
        right_layout.addLayout(check_bar)

        # 基础排班与品牌继承属性网格
        meta_grid = QGridLayout()
        meta_grid.setHorizontalSpacing(10)
        meta_grid.setVerticalSpacing(6)

        self.edt_d_room = QLineEdit()
        self.edt_d_brand = QLineEdit()
        self.edt_d_start = QLineEdit()
        self.edt_d_end = QLineEdit()
        self.edt_d_anchor = QLineEdit()
        self.cmb_d_send_link = QComboBox()
        self.cmb_d_send_link.setEditable(True)
        self.cmb_d_send_link.addItems(SEND_LINK_OPTIONS)
        self.cmb_d_pallet = QComboBox()
        self.cmb_d_pallet.setEditable(True)
        self.cmb_d_pallet.addItems(PALLET_PRESET_OPTIONS)
        self.chk_d_high_risk = QCheckBox("⚠️ 换绑高危")
        self.chk_d_high_risk.setStyleSheet("color: #DC2626; font-weight: bold;")
        self.edt_d_note = QLineEdit()
        self.edt_d_note.setPlaceholderText("品牌换绑/防错专属备注（可手动补充）")

        meta_grid.addWidget(QLabel("直播间："), 0, 0)
        meta_grid.addWidget(self.edt_d_room, 0, 1)
        meta_grid.addWidget(QLabel("品牌名："), 0, 2)
        meta_grid.addWidget(self.edt_d_brand, 0, 3)
        meta_grid.addWidget(QLabel("主播："), 0, 4)
        meta_grid.addWidget(self.edt_d_anchor, 0, 5)

        time_box = QHBoxLayout()
        time_box.addWidget(self.edt_d_start)
        time_box.addWidget(QLabel("-"))
        time_box.addWidget(self.edt_d_end)
        meta_grid.addWidget(QLabel("时段："), 1, 0)
        meta_grid.addLayout(time_box, 1, 1)
        meta_grid.addWidget(QLabel("发链接："), 1, 2)
        meta_grid.addWidget(self.cmb_d_send_link, 1, 3)
        meta_grid.addWidget(QLabel("货盘："), 1, 4)
        meta_grid.addWidget(self.cmb_d_pallet, 1, 5)

        meta_grid.addWidget(self.chk_d_high_risk, 2, 0, 1, 2)
        meta_grid.addWidget(QLabel("防错备注："), 2, 2)
        meta_grid.addWidget(self.edt_d_note, 2, 3, 1, 3)
        right_layout.addLayout(meta_grid)

        # 三栏详情 Tab：商品链接与秒杀 / 福袋规则 / 本场直播话术
        self.tabs = QTabWidget()

        # Tab 1: 商品链接与秒杀列表
        tab_links = QWidget()
        tl_layout = QVBoxLayout(tab_links)
        tl_tools = QHBoxLayout()
        tl_tools.addWidget(QLabel("支持纯手动增删改，也可点击上方【✨ AI 解析微信记录填入本场】自动拆解："))
        tl_tools.addStretch()
        btn_add_link = QPushButton("+ 手动添加商品行")
        btn_add_link.clicked.connect(lambda: self._append_detail_link_row({}))
        btn_del_link = QPushButton("删除选中商品行")
        btn_del_link.setProperty("role", "danger")
        btn_del_link.clicked.connect(self._remove_detail_link_row)
        tl_tools.addWidget(btn_add_link)
        tl_tools.addWidget(btn_del_link)
        tl_layout.addLayout(tl_tools)

        self.tbl_d_links = QTableWidget(0, 4)
        self.tbl_d_links.setHorizontalHeaderLabels(["序号", "商品名称", "商品 ID", "秒杀价 / 时间 / 库存限购说明"])
        self.tbl_d_links.setAlternatingRowColors(True)
        dlh = self.tbl_d_links.horizontalHeader()
        dlh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        dlh.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        dlh.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        dlh.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.tbl_d_links.setColumnWidth(1, 170)
        self.tbl_d_links.setColumnWidth(2, 165)
        tl_layout.addWidget(self.tbl_d_links, 1)
        self.tabs.addTab(tab_links, "🔗 链接与秒杀列表")

        # Tab 2: 福袋规则
        tab_bag = QWidget()
        bag_form = QFormLayout(tab_bag)
        bag_form.setContentsMargins(16, 16, 16, 16)
        bag_form.setSpacing(12)
        self.edt_d_bag_prize = QLineEdit()
        self.edt_d_bag_prize.setPlaceholderText("例如：正装洁面慕斯 1 瓶")
        self.edt_d_bag_cond = QLineEdit()
        self.edt_d_bag_cond.setPlaceholderText("例如：关注直播间 + 发送口令“秋冬水润”")
        self.edt_d_bag_duration = QLineEdit()
        self.edt_d_bag_duration.setPlaceholderText("例如：10 分钟")
        self.edt_d_bag_count = QLineEdit()
        self.edt_d_bag_count.setPlaceholderText("例如：每轮 3 个，整场共发 2 轮")
        bag_form.addRow("🎁 福袋奖品：", self.edt_d_bag_prize)
        bag_form.addRow("🔑 口令/参与条件：", self.edt_d_bag_cond)
        bag_form.addRow("⏱️ 发放时长：", self.edt_d_bag_duration)
        bag_form.addRow("📦 份数/备注：", self.edt_d_bag_count)
        self.tabs.addTab(tab_bag, "🎁 福袋规则")

        # Tab 3: 直播话术与临时叮嘱
        tab_script = QWidget()
        sc_layout = QVBoxLayout(tab_script)
        sc_tools = QHBoxLayout()
        sc_tools.addWidget(QLabel("本场核心口播话术、机制强调与违禁词叮嘱（同步保存至 本场直播话术.txt）："))
        sc_tools.addStretch()
        btn_copy_script = QPushButton("📋 一键复制话术")
        btn_copy_script.clicked.connect(self._copy_live_script)
        sc_tools.addWidget(btn_copy_script)
        sc_layout.addLayout(sc_tools)
        self.edt_d_script = QPlainTextEdit()
        self.edt_d_script.setPlaceholderText("在此输入或通过 AI 提取本场直播话术…")
        sc_layout.addWidget(self.edt_d_script, 1)
        self.tabs.addTab(tab_script, "🎙️ 直播话术与叮嘱")

        right_layout.addWidget(self.tabs, 1)

        # 底部保存与本地归档路径提示栏
        save_bar = QHBoxLayout()
        self.lbl_archive_path = QLabel("本地归档路径：（未选择场次）")
        self.lbl_archive_path.setStyleSheet("color: #64748B; font-size: 12px;")
        self.lbl_archive_path.setWordWrap(True)
        self.btn_save_detail = QPushButton("💾 保存修改并同步写入本地 TXT")
        self.btn_save_detail.setProperty("role", "primary")
        self.btn_save_detail.clicked.connect(self.save_current_schedule_detail)
        save_bar.addWidget(self.lbl_archive_path, 1)
        save_bar.addWidget(self.btn_save_detail)
        right_layout.addLayout(save_bar)

        splitter.addWidget(self.right_group)
        splitter.setStretchFactor(0, 5)
        splitter.setStretchFactor(1, 6)
        root.addWidget(splitter, 1)

        self._set_detail_enabled(False)

    # ==================== 日期与列表刷新 ====================

    def current_date_str(self) -> str:
        return self.date_picker.date().toString("yyyy-MM-dd")

    def _shift_date(self, delta_days: int) -> None:
        self.date_picker.setDate(self.date_picker.date().addDays(delta_days))

    def _on_toggle_only_mine(self, checked: bool) -> None:
        self.config.only_show_mine = checked
        ConfigManager.save(self.config)
        self._reload_schedule_table()

    def refresh_all(self, preserve_id: int | None = None) -> None:
        if preserve_id is None:
            preserve_id = self._current_schedule_id

        # 更新 AI 状态指示
        if self.config.gemini_api_key.strip():
            proxy_tag = f" | 代理: {self.config.proxy_url}" if self.config.proxy_url.strip() else ""
            self.lbl_ai_status.setText(f"🟢 Gemini AI 已就绪（{self.config.gemini_model}{proxy_tag}）")
        else:
            self.lbl_ai_status.setText("⚪ 纯手动离线模式（未配置 API Key，全部手动功能正常可用）")

        # 刷新直播间筛选下拉
        all_today = self.db.list_schedules(self.current_date_str(), only_mine=False)
        rooms = sorted({s["room_name"] for s in all_today if s.get("room_name")})
        prev_room = self.cmb_room_filter.currentText()
        self.cmb_room_filter.blockSignals(True)
        self.cmb_room_filter.clear()
        self.cmb_room_filter.addItem("全部直播间")
        self.cmb_room_filter.addItems(rooms)
        if prev_room in rooms:
            self.cmb_room_filter.setCurrentText(prev_room)
        self.cmb_room_filter.blockSignals(False)

        # 更新统计看板（基于当日全量或筛选）
        red_c = sum(1 for s in all_today if s.get("traffic_light") == "red")
        yel_c = sum(1 for s in all_today if s.get("traffic_light") == "yellow")
        grn_c = sum(1 for s in all_today if s.get("traffic_light") == "green")
        mine_c = sum(1 for s in all_today if s.get("is_mine"))
        self.lbl_stat_total.setText(f"当日排班：{len(all_today)} 场（归我负责 {mine_c} 场）")
        self.lbl_stat_red.setText(f"🔴 红灯高危：{red_c}")
        self.lbl_stat_yellow.setText(f"🟡 黄灯待办：{yel_c}")
        self.lbl_stat_green.setText(f"🟢 绿灯就绪：{grn_c}")

        self._reload_schedule_table(preserve_id=preserve_id)

    def _reload_schedule_table(self, preserve_id: int | None = None) -> None:
        if preserve_id is None:
            preserve_id = self._current_schedule_id

        self._schedules = self.db.list_schedules(
            self.current_date_str(),
            only_mine=self.chk_only_mine.isChecked(),
            room_filter=self.cmb_room_filter.currentText(),
        )

        self.tbl_schedules.blockSignals(True)
        self.tbl_schedules.setRowCount(len(self._schedules))
        target_row = -1

        light_badge = {
            "red": ("🔴 高危", QColor("#FEE2E2"), QColor("#B91C1C")),
            "yellow": ("🟡 待办", QColor("#FEF3C7"), QColor("#B45309")),
            "green": ("🟢 就绪", QColor("#DCFCE7"), QColor("#15803D")),
        }

        for r, s in enumerate(self._schedules):
            sid = int(s["id"])
            if preserve_id is not None and sid == int(preserve_id):
                target_row = r

            l_text, bg_color, fg_color = light_badge.get(
                str(s.get("traffic_light", "yellow")),
                ("🟡 待办", QColor("#FEF3C7"), QColor("#B45309")),
            )
            light_item = QTableWidgetItem(l_text)
            light_item.setData(Qt.ItemDataRole.UserRole, sid)
            light_item.setBackground(bg_color)
            light_item.setForeground(fg_color)
            light_item.setToolTip(str(s.get("traffic_reason", "")))

            brand_label = s["brand_name"]
            if s.get("rebind_high_risk"):
                brand_label = f"⚠️ {brand_label}"
            if int(s.get("merged_count", 1) or 1) > 1:
                brand_label = f"{brand_label} [连播×{s['merged_count']}]"

            progress_label = (
                f"{'群✓' if s.get('in_group') else '群✗'} / "
                f"{'扫✓' if s.get('rebind_done') else '扫✗'}"
            )

            self.tbl_schedules.setItem(r, 0, light_item)
            self.tbl_schedules.setItem(r, 1, QTableWidgetItem(f"{s['start_time']}-{s['end_time']}"))
            self.tbl_schedules.setItem(r, 2, QTableWidgetItem(s["room_name"]))
            brand_item = QTableWidgetItem(brand_label)
            brand_item.setToolTip(s.get("merged_detail") or s["brand_name"])
            self.tbl_schedules.setItem(r, 3, brand_item)
            self.tbl_schedules.setItem(r, 4, QTableWidgetItem(s.get("anchor_name") or "-"))
            self.tbl_schedules.setItem(r, 5, QTableWidgetItem("✓ 归我" if s.get("is_mine") else "-"))
            self.tbl_schedules.setItem(r, 6, QTableWidgetItem(progress_label))

        self.tbl_schedules.blockSignals(False)

        if self._schedules:
            select_idx = target_row if target_row >= 0 else 0
            self.tbl_schedules.selectRow(select_idx)
            self._on_schedule_selected()
        else:
            self._current_schedule_id = None
            self._clear_detail_panel()
            self._set_detail_enabled(False)

    # ==================== 右侧详情卡片渲染与保存 ====================

    def _set_detail_enabled(self, enabled: bool) -> None:
        for w in (
            self.chk_detail_mine,
            self.chk_detail_group,
            self.chk_detail_rebind,
            self.chk_detail_links_ok,
            self.btn_card_ai_chat,
            self.btn_open_session_dir,
            self.btn_delete_session,
            self.edt_d_room,
            self.edt_d_brand,
            self.edt_d_start,
            self.edt_d_end,
            self.edt_d_anchor,
            self.cmb_d_send_link,
            self.cmb_d_pallet,
            self.chk_d_high_risk,
            self.edt_d_note,
            self.tabs,
            self.btn_save_detail,
        ):
            w.setEnabled(enabled)

    def _clear_detail_panel(self) -> None:
        self._loading_detail = True
        self.lbl_light_banner.setText("当前日期暂无排班记录，可点击顶部【📸 AI 导入排班图】或【+ 手动新增排班】创建。")
        self.lbl_light_banner.setStyleSheet(
            "background-color: #F1F5F9; color: #334155; border: 1px solid #CBD5E1; border-radius: 6px; padding: 8px 12px;"
        )
        for edt in (
            self.edt_d_room,
            self.edt_d_brand,
            self.edt_d_start,
            self.edt_d_end,
            self.edt_d_anchor,
            self.edt_d_note,
            self.edt_d_bag_prize,
            self.edt_d_bag_cond,
            self.edt_d_bag_duration,
            self.edt_d_bag_count,
        ):
            edt.clear()
        self.edt_d_script.clear()
        self.tbl_d_links.setRowCount(0)
        self.lbl_archive_path.setText("本地归档路径：（未选择场次）")
        self._loading_detail = False

    def _on_schedule_selected(self) -> None:
        row = self.tbl_schedules.currentRow()
        if row < 0 or row >= len(self._schedules):
            return
        sid = int(self._schedules[row]["id"])
        fresh = self.db.get_schedule(sid)
        if not fresh:
            return
        self._current_schedule_id = sid
        self._set_detail_enabled(True)
        self._populate_detail_panel(fresh)

    def _populate_detail_panel(self, s: dict[str, Any]) -> None:
        self._loading_detail = True

        light = str(s.get("traffic_light", "yellow"))
        reason = str(s.get("traffic_reason", "") or "")
        merged_str = f" | 🔗 连播合并：{s.get('merged_detail')}" if int(s.get("merged_count", 1) or 1) > 1 else ""
        if light == "red":
            self.lbl_light_banner.setText(f"🔴 【红灯高危预警】{reason}{merged_str}")
            self.lbl_light_banner.setStyleSheet(
                "background-color: #FEF2F2; color: #B91C1C; border: 1.5px solid #F87171; "
                "border-radius: 6px; padding: 8px 12px; font-weight: bold;"
            )
        elif light == "green":
            self.lbl_light_banner.setText(f"🟢 【绿灯安全就绪】{reason}{merged_str}")
            self.lbl_light_banner.setStyleSheet(
                "background-color: #F0FDF4; color: #15803D; border: 1.5px solid #4ADE80; "
                "border-radius: 6px; padding: 8px 12px; font-weight: bold;"
            )
        else:
            self.lbl_light_banner.setText(f"🟡 【黄灯待办提醒】{reason}{merged_str}")
            self.lbl_light_banner.setStyleSheet(
                "background-color: #FFFBEB; color: #B45309; border: 1.5px solid #FBBF24; "
                "border-radius: 6px; padding: 8px 12px; font-weight: bold;"
            )

        self.chk_detail_mine.setChecked(bool(s.get("is_mine")))
        self.chk_detail_group.setChecked(bool(s.get("in_group")))
        self.chk_detail_rebind.setChecked(bool(s.get("rebind_done")))
        self.chk_detail_links_ok.setChecked(bool(s.get("links_checked")))

        self.edt_d_room.setText(s.get("room_name", ""))
        self.edt_d_brand.setText(s.get("brand_name", ""))
        self.edt_d_start.setText(s.get("start_time", ""))
        self.edt_d_end.setText(s.get("end_time", ""))
        self.edt_d_anchor.setText(s.get("anchor_name", ""))
        self.cmb_d_send_link.setCurrentText(s.get("send_link_mode", SEND_LINK_OPTIONS[0]))
        self.cmb_d_pallet.setCurrentText(s.get("pallet_preset", PALLET_PRESET_OPTIONS[0]))
        self.chk_d_high_risk.setChecked(bool(s.get("rebind_high_risk")))
        self.edt_d_note.setText(s.get("rebind_note", ""))

        # 商品链接表
        links = s.get("links") or []
        self.tbl_d_links.setRowCount(0)
        for item in links:
            self._append_detail_link_row(item)
        self.tabs.setTabText(0, f"🔗 链接与秒杀列表 ({len(links)})")

        # 福袋
        bag = s.get("lucky_bag") or {}
        self.edt_d_bag_prize.setText(str(bag.get("prize", "") or ""))
        self.edt_d_bag_cond.setText(str(bag.get("condition", "") or ""))
        self.edt_d_bag_duration.setText(str(bag.get("duration", "") or ""))
        self.edt_d_bag_count.setText(str(bag.get("count", "") or ""))

        # 话术
        self.edt_d_script.setPlainText(str(s.get("live_script", "") or ""))

        arch = s.get("archive_dir", "") or "（勾选[归我负责]或点击保存后自动创建本地文件夹）"
        self.lbl_archive_path.setText(f"📂 本地归档：{arch}")

        self._loading_detail = False

    def _append_detail_link_row(self, item: dict[str, Any]) -> None:
        r = self.tbl_d_links.rowCount()
        self.tbl_d_links.insertRow(r)
        seq_str = str(item.get("seq") or (r + 1))
        self.tbl_d_links.setItem(r, 0, QTableWidgetItem(seq_str))
        self.tbl_d_links.setItem(r, 1, QTableWidgetItem(str(item.get("name", "") or "")))
        self.tbl_d_links.setItem(r, 2, QTableWidgetItem(str(item.get("product_id", "") or "")))
        self.tbl_d_links.setItem(r, 3, QTableWidgetItem(str(item.get("flash_rule", "") or "")))

    def _remove_detail_link_row(self) -> None:
        r = self.tbl_d_links.currentRow()
        if r >= 0:
            self.tbl_d_links.removeRow(r)

    def _collect_detail_links(self) -> list[dict[str, Any]]:
        links: list[dict[str, Any]] = []
        for r in range(self.tbl_d_links.rowCount()):
            seq_raw = (self.tbl_d_links.item(r, 0).text() if self.tbl_d_links.item(r, 0) else "").strip()
            name = (self.tbl_d_links.item(r, 1).text() if self.tbl_d_links.item(r, 1) else "").strip()
            pid = (self.tbl_d_links.item(r, 2).text() if self.tbl_d_links.item(r, 2) else "").strip()
            rule = (self.tbl_d_links.item(r, 3).text() if self.tbl_d_links.item(r, 3) else "").strip()
            if not (name or pid or rule):
                continue
            try:
                seq = int(seq_raw)
            except ValueError:
                seq = r + 1
            links.append({"seq": seq, "name": name, "product_id": pid, "flash_rule": rule})
        return links

    def _on_quick_check_toggled(self) -> None:
        if self._loading_detail or self._current_schedule_id is None:
            return
        self.db.update_schedule(
            self._current_schedule_id,
            {
                "is_mine": self.chk_detail_mine.isChecked(),
                "in_group": self.chk_detail_group.isChecked(),
                "rebind_done": self.chk_detail_rebind.isChecked(),
                "links_checked": self.chk_detail_links_ok.isChecked(),
            },
        )
        self.engine.recalculate_date(self.current_date_str(), archive_root=self.config.archive_root)
        self.refresh_all(preserve_id=self._current_schedule_id)

    def save_current_schedule_detail(self, show_toast: bool = True) -> None:
        if self._current_schedule_id is None:
            return
        room = self.edt_d_room.text().strip()
        brand = self.edt_d_brand.text().strip()
        if not room or not brand:
            QMessageBox.warning(self, "必填项为空", "【直播间】与【品牌名】不能为空！")
            return
        try:
            start_norm = normalize_time_str(self.edt_d_start.text().strip())
            end_norm = normalize_time_str(self.edt_d_end.text().strip())
        except ValueError as exc:
            QMessageBox.warning(self, "时间格式错误", str(exc))
            return

        links = self._collect_detail_links()
        lucky_bag = {
            "prize": self.edt_d_bag_prize.text().strip(),
            "condition": self.edt_d_bag_cond.text().strip(),
            "duration": self.edt_d_bag_duration.text().strip(),
            "count": self.edt_d_bag_count.text().strip(),
        }
        live_script = self.edt_d_script.toPlainText().strip()

        self.db.update_schedule(
            self._current_schedule_id,
            {
                "room_name": room,
                "brand_name": brand,
                "start_time": start_norm,
                "end_time": end_norm,
                "anchor_name": self.edt_d_anchor.text().strip(),
                "is_mine": self.chk_detail_mine.isChecked(),
                "in_group": self.chk_detail_group.isChecked(),
                "rebind_done": self.chk_detail_rebind.isChecked(),
                "links_checked": self.chk_detail_links_ok.isChecked(),
                "send_link_mode": self.cmb_d_send_link.currentText().strip() or SEND_LINK_OPTIONS[0],
                "pallet_preset": self.cmb_d_pallet.currentText().strip() or PALLET_PRESET_OPTIONS[0],
                "rebind_high_risk": self.chk_d_high_risk.isChecked(),
                "rebind_note": self.edt_d_note.text().strip(),
                "links": links,
                "lucky_bag": lucky_bag,
                "live_script": live_script,
            },
        )
        # 同步确保品牌常驻档案存在
        self.db.ensure_brand_profile(brand, default_room=room)
        self.engine.recalculate_date(self.current_date_str(), archive_root=self.config.archive_root)

        updated = self.db.get_schedule(self._current_schedule_id)
        if updated:
            folder = sync_session_archive_files(
                updated,
                custom_archive_root=self.config.archive_root,
                force_create=True,
            )
            if folder:
                self.db.update_schedule(int(updated["id"]), {"archive_dir": str(folder)})

        self.refresh_all(preserve_id=self._current_schedule_id)
        if show_toast:
            QMessageBox.information(
                self,
                "✅ 已保存并同步本地 TXT",
                "本场数据已更新，并已同步写入本地文件夹下的：\n• 本场配置总表.txt\n• 本场直播话术.txt",
            )

    def _copy_live_script(self) -> None:
        text = self.edt_d_script.toPlainText().strip()
        if not text:
            QMessageBox.information(self, "提示", "当前直播话术为空。")
            return
        QGuiApplication.clipboard().setText(text)
        QMessageBox.information(self, "已复制", "本场直播话术已复制到系统剪贴板！")

    # ==================== 核心功能弹窗触发 ====================

    def open_settings(self) -> None:
        dlg = SettingsDialog(self.config, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.config = dlg.updated_config
            self.refresh_all()

    def open_brand_archive(self) -> None:
        dlg = BrandArchiveDialog(self.db, parent=self)
        dlg.exec()
        if dlg.changed:
            self.engine.recalculate_date(self.current_date_str(), archive_root=self.config.archive_root)
            self.refresh_all()

    def open_manual_add_schedule(self) -> None:
        dlg = ManualScheduleDialog(self.db, default_date=self.current_date_str(), parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.result_row:
            target_date = dlg.selected_date
            self.engine.import_preview_rows(
                schedule_date=target_date,
                rows=[dlg.result_row],
                archive_root=self.config.archive_root,
                replace_existing_date=False,
            )
            qd = QDate.fromString(target_date, "yyyy-MM-dd")
            if qd.isValid() and qd != self.date_picker.date():
                self.date_picker.setDate(qd)
            else:
                self.refresh_all()

    def open_ai_schedule_import(self) -> None:
        dlg = ScheduleImageImportDialog(
            config=self.config,
            db=self.db,
            default_date=None,  # 默认排班归属日期为明天，用户也可一键切今天
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.confirmed_rows:
            stats = self.engine.import_preview_rows(
                schedule_date=dlg.target_date,
                rows=dlg.confirmed_rows,
                archive_root=self.config.archive_root,
                replace_existing_date=dlg.replace_existing_date,
            )
            qd = QDate.fromString(dlg.target_date, "yyyy-MM-dd")
            if qd.isValid() and qd != self.date_picker.date():
                self.date_picker.setDate(qd)
            else:
                self.refresh_all()

            QMessageBox.information(
                self,
                "✅ 排班批量导入与防错计算完成",
                f"已成功导入归属日期【{dlg.target_date}】的排班数据！\n\n"
                f"• 原始导入行数：{stats.get('inserted_raw_count', 0)} 行\n"
                f"• 同房间同品牌连播合并：{stats.get('merged_operations', 0)} 次（最终 {stats.get('total_sessions', 0)} 场）\n"
                f"• 品牌档案自动匹配：老品牌继承 {stats.get('inherited_brands_count', 0)} 个 / 新品牌建档 {stats.get('new_brands_count', 0)} 个\n"
                f"• 扫号红绿灯统计：🔴红灯 {stats.get('red_count', 0)} | 🟡黄灯 {stats.get('yellow_count', 0)} | 🟢绿灯 {stats.get('green_count', 0)}\n"
                f"• 已自动创建【归我负责】本地归档目录：{stats.get('archived_count', 0)} 个",
            )

    def open_ai_chat_parse(self, target_schedule_id: int | None = None) -> None:
        all_today = self.db.list_schedules(self.current_date_str(), only_mine=False)
        if not all_today:
            QMessageBox.information(
                self,
                "尚无目标场次",
                f"当前日期（{self.current_date_str()}）还没有任何排班场次。\n请先通过【📸 AI 导入排班图】或【+ 手动新增排班】创建场次后再解析聊天记录。",
            )
            return

        dlg = ChatParseConfirmDialog(
            config=self.config,
            schedules=all_today,
            selected_schedule_id=target_schedule_id or self._current_schedule_id,
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.confirmed_payload and dlg.target_schedule_id:
            target = self.db.get_schedule(dlg.target_schedule_id)
            if not target:
                return
            merged_fields = merge_chat_data_into_schedule(
                existing_schedule=target,
                parsed_data=dlg.confirmed_payload,
                mode=dlg.write_mode,
            )
            self.db.update_schedule(dlg.target_schedule_id, merged_fields)
            fresh = self.db.get_schedule(dlg.target_schedule_id)
            folder: Path | None = None
            if fresh:
                folder = sync_session_archive_files(
                    fresh,
                    custom_archive_root=self.config.archive_root,
                    force_create=True,
                )
                if folder:
                    self.db.update_schedule(dlg.target_schedule_id, {"archive_dir": str(folder)})

            self._current_schedule_id = dlg.target_schedule_id
            self.refresh_all(preserve_id=dlg.target_schedule_id)
            QMessageBox.information(
                self,
                "✅ 已确认填入并同步本地归档",
                f"AI 拆解的【链接与秒杀】【福袋规则】【直播话术】已按【{'覆盖' if dlg.write_mode == 'overwrite' else '追加'}】方式填入！\n\n"
                f"已立即同步写入本地文件：\n"
                f"• {folder / '本场配置总表.txt' if folder else '本场配置总表.txt'}\n"
                f"• {folder / '本场直播话术.txt' if folder else '本场直播话术.txt'}",
            )

    def _manual_recalculate(self) -> None:
        stats = self.engine.recalculate_date(self.current_date_str(), archive_root=self.config.archive_root)
        self.refresh_all()
        QMessageBox.information(
            self,
            "重算完成",
            f"已完成【{self.current_date_str()}】排班重算：\n"
            f"• 连播自动合并：{stats['merged_operations']} 次\n"
            f"• 🔴 红灯 {stats['red_count']} | 🟡 黄灯 {stats['yellow_count']} | 🟢 绿灯 {stats['green_count']}",
        )

    def delete_current_schedule(self) -> None:
        if self._current_schedule_id is None:
            return
        curr = self.db.get_schedule(self._current_schedule_id)
        if not curr:
            return
        ans = QMessageBox.question(
            self,
            "确认删除场次",
            f"确定要删除【{curr['room_name']} | {curr['start_time']}-{curr['end_time']} | {curr['brand_name']}】吗？",
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.db.delete_schedule(self._current_schedule_id)
            self._current_schedule_id = None
            self.engine.recalculate_date(self.current_date_str(), archive_root=self.config.archive_root)
            self.refresh_all()

    def open_root_archive_folder(self) -> None:
        folder = resolve_archive_root(self.config.archive_root)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def open_current_session_folder(self) -> None:
        if self._current_schedule_id is None:
            return
        curr = self.db.get_schedule(self._current_schedule_id)
        if not curr:
            return
        folder = sync_session_archive_files(
            curr,
            custom_archive_root=self.config.archive_root,
            force_create=True,
        )
        if folder:
            self.db.update_schedule(self._current_schedule_id, {"archive_dir": str(folder)})
            self.lbl_archive_path.setText(f"📂 本地归档：{folder}")
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
