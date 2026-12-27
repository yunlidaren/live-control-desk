"""功能 1：粘贴/导入排班表截图 → 预览认领 → 批量生成任务 (`ui/schedule_import_dialog.py`)。

包含两步式防呆交互：
1. `ScheduleImageImportDialog`：
   - 支持直接按 `Ctrl+V` 读取剪贴板里的排班表截图（兼容剪贴板位图或复制的图片文件）、拖拽图片或选择本地图片文件；
   - 手动选择本次排班归属日期（默认明天，支持一键切今天/明天）；
   - 通过 `QThread` 调用 `GeminiAIParser.parse_schedule_image`，界面展示“正在智能识别中…”。
2. `SchedulePreviewClaimDialog`（【关键防呆交互】导入前预览与“我的任务”快速认领弹窗）：
   - 绝不直接写入数据库！先展示可双击修改的表格：
     `[✓ 归我负责]`、`直播间`、`品牌名`、`开始时间`、`结束时间`、`主播`、`[已进对接群]`（默认未勾）、`删除行`；
   - 支持全选、反选、按直播间一键勾选“归我负责”，也支持手动补录一行；
   - 点击 `[确认导入]` 后返回确认后的清洗数据，交由 `ScheduleEngine` 批量写库、匹配品牌档案、合并连播、计算红绿灯并创建本地归档目录。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QBuffer, QByteArray, QDate, QIODevice, Qt
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QGuiApplication, QImage, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.config_manager import AppConfig
from core.database import DatabaseManager
from core.time_utils import normalize_start_end, normalize_time_str
from services.ai_parser import GeminiAIParser
from ui.workers import run_in_ai_thread


def qimage_to_png_bytes(image: QImage) -> bytes:
    """使用 Qt 原生图像插件将 QImage 编码为 PNG 字节流，无需依赖 Pillow。"""
    byte_array = QByteArray()
    buffer = QBuffer(byte_array)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    ok = image.save(buffer, "PNG")
    buffer.close()
    if not ok or byte_array.isEmpty():
        raise RuntimeError("图片编码为 PNG 失败，请检查 Qt imageformats 插件或更换图片格式。")
    return bytes(byte_array.data())


class SchedulePreviewClaimDialog(QDialog):
    """【关键防呆交互】导入前预览与“我的任务”快速认领弹窗。"""

    COL_MINE = 0
    COL_ROOM = 1
    COL_BRAND = 2
    COL_START = 3
    COL_END = 4
    COL_ANCHOR = 5
    COL_GROUP = 6
    COL_DEL = 7

    def __init__(
        self,
        db: DatabaseManager,
        schedule_date: str,
        parsed_rows: list[dict[str, Any]],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.db = db
        self.schedule_date = schedule_date
        self.confirmed_rows: list[dict[str, Any]] = []
        self.replace_existing_date = False
        self._existing_brands = {b["brand_name"].strip().lower(): b for b in self.db.list_brands()}

        self.setWindowTitle(f"📋 排班识别结果预览与“我的任务”快速认领（归属日期：{schedule_date}）")
        self.resize(1040, 620)
        self._build_ui()
        self._populate_rows(parsed_rows)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        banner = QLabel(
            "💡 防呆提示：当前尚未写入数据库！请双击单元格核对或修正个别 AI 识别错别字，"
            "勾选【✓ 归我负责】的场次后点击右下角【确认导入】。"
        )
        banner.setWordWrap(True)
        banner.setStyleSheet(
            "background-color: #EFF6FF; color: #1E40AF; border: 1px solid #BFDBFE; "
            "border-radius: 6px; padding: 8px 12px; font-weight: bold;"
        )
        root.addWidget(banner)

        # 快捷认领工具栏
        tool_row = QHBoxLayout()
        btn_all = QPushButton("☑ 全选归我负责")
        btn_all.clicked.connect(lambda: self._set_all_mine(True))
        btn_invert = QPushButton("⇄ 反选")
        btn_invert.clicked.connect(self._invert_mine)
        btn_none = QPushButton("☐ 全不选")
        btn_none.clicked.connect(lambda: self._set_all_mine(False))

        tool_row.addWidget(btn_all)
        tool_row.addWidget(btn_invert)
        tool_row.addWidget(btn_none)
        tool_row.addSpacing(12)

        tool_row.addWidget(QLabel("按直播间一键勾选："))
        self.cmb_room_claim = QComboBox()
        self.cmb_room_claim.setMinimumWidth(130)
        btn_claim_room_only = QPushButton("🎯 仅勾选该直播间")
        btn_claim_room_only.clicked.connect(lambda: self._claim_by_room(exclusive=True))
        btn_claim_room_add = QPushButton("+ 追加勾选该直播间")
        btn_claim_room_add.clicked.connect(lambda: self._claim_by_room(exclusive=False))

        tool_row.addWidget(self.cmb_room_claim)
        tool_row.addWidget(btn_claim_room_only)
        tool_row.addWidget(btn_claim_room_add)
        tool_row.addStretch()

        btn_add_row = QPushButton("+ 补录一行")
        btn_add_row.clicked.connect(self._append_blank_row)
        tool_row.addWidget(btn_add_row)
        root.addLayout(tool_row)

        # 动态直播间快捷按钮条
        self.room_chips_layout = QHBoxLayout()
        self.room_chips_layout.setSpacing(6)
        root.addLayout(self.room_chips_layout)

        # 可编辑预览表格
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(
            [
                "✓ 归我负责",
                "直播间（双击可改）",
                "品牌名（双击可改）",
                "开始时间",
                "结束时间",
                "主播（双击可改）",
                "已进对接群",
                "删除行",
            ]
        )
        self.table.setAlternatingRowColors(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(self.COL_MINE, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_ROOM, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(self.COL_BRAND, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(self.COL_START, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_END, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_ANCHOR, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(self.COL_GROUP, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_DEL, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setColumnWidth(self.COL_ROOM, 120)
        self.table.setColumnWidth(self.COL_ANCHOR, 130)
        self.table.itemChanged.connect(self._update_summary_label)
        root.addWidget(self.table, 1)

        # 底部状态与确认栏
        footer = QHBoxLayout()
        self.lbl_summary = QLabel("")
        self.lbl_summary.setStyleSheet("font-weight: bold; color: #334155;")
        self.chk_replace_date = QCheckBox(f"覆盖清空 {self.schedule_date} 原有已存排班")
        self.chk_replace_date.setChecked(False)

        btn_cancel = QPushButton("返回重选")
        btn_cancel.clicked.connect(self.reject)
        self.btn_confirm = QPushButton("✅ 确认导入（自动匹配档案 + 合并连播 + 建归档目录）")
        self.btn_confirm.setProperty("role", "success")
        self.btn_confirm.clicked.connect(self._on_confirm_import)

        footer.addWidget(self.lbl_summary)
        footer.addSpacing(16)
        footer.addWidget(self.chk_replace_date)
        footer.addStretch()
        footer.addWidget(btn_cancel)
        footer.addWidget(self.btn_confirm)
        root.addLayout(footer)

    def _populate_rows(self, rows: list[dict[str, Any]]) -> None:
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        for row_data in rows:
            self._insert_table_row(row_data)
        self.table.blockSignals(False)
        self._rebuild_room_selectors()
        self._update_summary_label()

    def _insert_table_row(self, row_data: dict[str, Any]) -> None:
        r = self.table.rowCount()
        self.table.insertRow(r)

        # 0. [✓ 归我负责] 复选框
        mine_item = QTableWidgetItem("归我负责")
        mine_item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        mine_item.setCheckState(
            Qt.CheckState.Checked if row_data.get("is_mine", True) else Qt.CheckState.Unchecked
        )
        self.table.setItem(r, self.COL_MINE, mine_item)

        # 1~5. 可双击编辑文本列
        room_str = str(row_data.get("room_name", "") or "").strip()
        brand_str = str(row_data.get("brand_name", "") or "").strip()
        start_str, end_str = normalize_start_end(
            str(row_data.get("start_time", "10:00")),
            str(row_data.get("end_time", "14:00")),
        )
        anchor_str = str(row_data.get("anchor_name", "") or "").strip()

        self.table.setItem(r, self.COL_ROOM, QTableWidgetItem(room_str))

        brand_item = QTableWidgetItem(brand_str)
        matched = self._existing_brands.get(brand_str.lower())
        if matched:
            risk_tag = "⚠️换绑高危" if matched["rebind_high_risk"] else "常规"
            brand_item.setToolTip(
                f"已匹配老品牌档案：{matched['send_link_mode']} | {matched['pallet_preset']} | {risk_tag}"
            )
        else:
            brand_item.setToolTip("新品牌：导入时将自动创建默认常驻档案")
        self.table.setItem(r, self.COL_BRAND, brand_item)

        self.table.setItem(r, self.COL_START, QTableWidgetItem(start_str))
        self.table.setItem(r, self.COL_END, QTableWidgetItem(end_str))
        self.table.setItem(r, self.COL_ANCHOR, QTableWidgetItem(anchor_str))

        # 6. [已进对接群] 复选框（默认未勾）
        group_item = QTableWidgetItem("已进群")
        group_item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        group_item.setCheckState(
            Qt.CheckState.Checked if row_data.get("in_group", False) else Qt.CheckState.Unchecked
        )
        self.table.setItem(r, self.COL_GROUP, group_item)

        # 7. 删除行按钮
        btn_del = QPushButton("🗑 删除")
        btn_del.setProperty("role", "danger")
        btn_del.clicked.connect(self._on_delete_button_clicked)
        self.table.setCellWidget(r, self.COL_DEL, btn_del)

    def _append_blank_row(self) -> None:
        self._insert_table_row(
            {
                "room_name": "直播间1",
                "brand_name": "待填品牌",
                "start_time": "10:00",
                "end_time": "14:00",
                "anchor_name": "",
                "is_mine": True,
                "in_group": False,
            }
        )
        self._rebuild_room_selectors()
        self._update_summary_label()
        self.table.scrollToBottom()

    def _on_delete_button_clicked(self) -> None:
        sender = self.sender()
        if sender is None:
            return
        for r in range(self.table.rowCount()):
            if self.table.cellWidget(r, self.COL_DEL) is sender:
                self.table.removeRow(r)
                break
        self._rebuild_room_selectors()
        self._update_summary_label()

    def _rebuild_room_selectors(self) -> None:
        rooms: list[str] = []
        for r in range(self.table.rowCount()):
            it = self.table.item(r, self.COL_ROOM)
            val = (it.text() if it else "").strip()
            if val and val not in rooms:
                rooms.append(val)

        current = self.cmb_room_claim.currentText()
        self.cmb_room_claim.clear()
        self.cmb_room_claim.addItems(rooms)
        if current in rooms:
            self.cmb_room_claim.setCurrentText(current)

        # 刷新直播间快捷胶囊按钮
        while self.room_chips_layout.count():
            child = self.room_chips_layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()

        if rooms:
            lbl = QLabel("快捷切换房间勾选：")
            lbl.setStyleSheet("color: #64748B; font-size: 12px;")
            self.room_chips_layout.addWidget(lbl)
            for rm in rooms:
                btn = QPushButton(f"🏠 {rm}")
                btn.setToolTip(f"点击切换【{rm}】所有场次的“归我负责”勾选状态")
                btn.clicked.connect(lambda _checked=False, room_target=rm: self._toggle_room(room_target))
                self.room_chips_layout.addWidget(btn)
            self.room_chips_layout.addStretch()

    def _set_all_mine(self, checked: bool) -> None:
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        self.table.blockSignals(True)
        for r in range(self.table.rowCount()):
            it = self.table.item(r, self.COL_MINE)
            if it:
                it.setCheckState(state)
        self.table.blockSignals(False)
        self._update_summary_label()

    def _invert_mine(self) -> None:
        self.table.blockSignals(True)
        for r in range(self.table.rowCount()):
            it = self.table.item(r, self.COL_MINE)
            if it:
                it.setCheckState(
                    Qt.CheckState.Unchecked
                    if it.checkState() == Qt.CheckState.Checked
                    else Qt.CheckState.Checked
                )
        self.table.blockSignals(False)
        self._update_summary_label()

    def _claim_by_room(self, exclusive: bool) -> None:
        target = self.cmb_room_claim.currentText().strip()
        if not target:
            return
        self.table.blockSignals(True)
        for r in range(self.table.rowCount()):
            room_it = self.table.item(r, self.COL_ROOM)
            mine_it = self.table.item(r, self.COL_MINE)
            if not mine_it:
                continue
            rm = (room_it.text() if room_it else "").strip()
            if rm == target:
                mine_it.setCheckState(Qt.CheckState.Checked)
            elif exclusive:
                mine_it.setCheckState(Qt.CheckState.Unchecked)
        self.table.blockSignals(False)
        self._update_summary_label()

    def _toggle_room(self, room_target: str) -> None:
        matching_rows = []
        all_checked = True
        for r in range(self.table.rowCount()):
            room_it = self.table.item(r, self.COL_ROOM)
            mine_it = self.table.item(r, self.COL_MINE)
            if room_it and mine_it and room_it.text().strip() == room_target:
                matching_rows.append(mine_it)
                if mine_it.checkState() != Qt.CheckState.Checked:
                    all_checked = False
        new_state = Qt.CheckState.Unchecked if all_checked else Qt.CheckState.Checked
        self.table.blockSignals(True)
        for mine_it in matching_rows:
            mine_it.setCheckState(new_state)
        self.table.blockSignals(False)
        self._update_summary_label()

    def _update_summary_label(self) -> None:
        total = self.table.rowCount()
        mine = 0
        for r in range(total):
            it = self.table.item(r, self.COL_MINE)
            if it and it.checkState() == Qt.CheckState.Checked:
                mine += 1
        self.lbl_summary.setText(f"共 {total} 条排班行 | 已勾选【归我负责】：{mine} 条")

    def _on_confirm_import(self) -> None:
        if self.table.rowCount() == 0:
            QMessageBox.warning(self, "列表为空", "当前没有可导入的排班行，请先补录或返回重新识别。")
            return

        collected: list[dict[str, Any]] = []
        for r in range(self.table.rowCount()):
            room = (self.table.item(r, self.COL_ROOM).text() if self.table.item(r, self.COL_ROOM) else "").strip()
            brand = (self.table.item(r, self.COL_BRAND).text() if self.table.item(r, self.COL_BRAND) else "").strip()
            start_raw = (self.table.item(r, self.COL_START).text() if self.table.item(r, self.COL_START) else "").strip()
            end_raw = (self.table.item(r, self.COL_END).text() if self.table.item(r, self.COL_END) else "").strip()
            anchor = (self.table.item(r, self.COL_ANCHOR).text() if self.table.item(r, self.COL_ANCHOR) else "").strip()
            mine_it = self.table.item(r, self.COL_MINE)
            group_it = self.table.item(r, self.COL_GROUP)

            if not room or not brand:
                QMessageBox.warning(self, "字段缺失", f"第 {r + 1} 行的【直播间】或【品牌名】为空，请双击补齐或删除该行。")
                self.table.selectRow(r)
                return

            try:
                start_norm = normalize_time_str(start_raw)
                end_norm = normalize_time_str(end_raw)
            except ValueError as exc:
                QMessageBox.warning(self, "时间格式有误", f"第 {r + 1} 行时间格式错误：{exc}")
                self.table.selectRow(r)
                return

            collected.append(
                {
                    "room_name": room,
                    "brand_name": brand,
                    "start_time": start_norm,
                    "end_time": end_norm,
                    "anchor_name": anchor,
                    "is_mine": bool(mine_it and mine_it.checkState() == Qt.CheckState.Checked),
                    "in_group": bool(group_it and group_it.checkState() == Qt.CheckState.Checked),
                }
            )

        self.confirmed_rows = collected
        self.replace_existing_date = self.chk_replace_date.isChecked()
        self.accept()


class ScheduleImageImportDialog(QDialog):
    """功能 1 入口弹窗：粘贴（Ctrl+V）/ 选择排班表截图 + 选择排班归属日期 → AI 识别并打开预览认领框。"""

    def __init__(
        self,
        config: AppConfig,
        db: DatabaseManager,
        default_date: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.db = db
        self.setWindowTitle("📸 AI 导入排班表截图（支持 Ctrl+V 直接粘贴截图）")
        self.resize(680, 520)
        self.setAcceptDrops(True)

        self._image_bytes: bytes = b""
        self._image_mime: str = "image/png"
        self.confirmed_rows: list[dict[str, Any]] = []
        self.target_date: str = ""
        self.replace_existing_date: bool = False

        self._build_ui(default_date)

        # 绑定 Ctrl+V 快捷键
        self._paste_shortcut = QShortcut(QKeySequence.StandardKey.Paste, self)
        self._paste_shortcut.activated.connect(self.load_from_clipboard)

    def _build_ui(self, default_date: str | None) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        # 1. 排班归属日期选择栏（默认明天，支持一键切换今天/明天）
        date_bar = QHBoxLayout()
        date_bar.addWidget(QLabel("📅 本次排班归属日期："))
        self.date_edit = QDateEdit()
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("yyyy-MM-dd")
        tomorrow = QDate.currentDate().addDays(1)
        if default_date:
            qd = QDate.fromString(default_date, "yyyy-MM-dd")
            self.date_edit.setDate(qd if qd.isValid() else tomorrow)
        else:
            self.date_edit.setDate(tomorrow)

        btn_today = QPushButton("设为今天")
        btn_today.clicked.connect(lambda: self.date_edit.setDate(QDate.currentDate()))
        btn_tomorrow = QPushButton("设为明天（默认）")
        btn_tomorrow.clicked.connect(lambda: self.date_edit.setDate(QDate.currentDate().addDays(1)))

        date_bar.addWidget(self.date_edit)
        date_bar.addWidget(btn_today)
        date_bar.addWidget(btn_tomorrow)
        date_bar.addStretch()
        root.addLayout(date_bar)

        # 2. 图片粘贴/拖拽预览框
        self.preview_frame = QFrame()
        self.preview_frame.setStyleSheet(
            "QFrame { background-color: #FFFFFF; border: 2px dashed #94A3B8; border-radius: 10px; }"
        )
        frame_layout = QVBoxLayout(self.preview_frame)
        frame_layout.setContentsMargins(12, 12, 12, 12)

        self.lbl_preview = QLabel(
            "📋 直接按 Ctrl + V 粘贴微信/钉钉/飞书排班表截图\n\n"
            "或将排班表图片拖拽至此处，或点击下方【选择本地图片文件】"
        )
        self.lbl_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_preview.setWordWrap(True)
        self.lbl_preview.setStyleSheet("color: #475569; font-size: 14px; border: none;")
        frame_layout.addWidget(self.lbl_preview, 1)
        root.addWidget(self.preview_frame, 1)

        # 3. 图片来源操作行
        src_row = QHBoxLayout()
        btn_paste = QPushButton("📋 读取剪贴板截图 (Ctrl+V)")
        btn_paste.clicked.connect(self.load_from_clipboard)
        btn_file = QPushButton("📂 选择本地图片文件…")
        btn_file.clicked.connect(self.load_from_file)
        self.lbl_img_meta = QLabel("当前未载入图片")
        self.lbl_img_meta.setStyleSheet("color: #64748B; font-size: 12px;")

        src_row.addWidget(btn_paste)
        src_row.addWidget(btn_file)
        src_row.addWidget(self.lbl_img_meta, 1)
        root.addLayout(src_row)

        # 4. 底部识别按钮
        footer = QHBoxLayout()
        footer.addStretch()
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        self.btn_recognize = QPushButton("🚀 开始 AI 识别并进入预览认领")
        self.btn_recognize.setProperty("role", "ai")
        self.btn_recognize.clicked.connect(self._on_start_recognize)
        footer.addWidget(btn_cancel)
        footer.addWidget(self.btn_recognize)
        root.addLayout(footer)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls() or event.mimeData().hasImage():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        mime = event.mimeData()
        if mime.hasUrls():
            for u in mime.urls():
                if u.isLocalFile():
                    self._load_file_path(Path(u.toLocalFile()))
                    return
        if mime.hasImage():
            img = QImage(mime.imageData())
            if not img.isNull():
                self._set_qimage(img, source_label="拖拽图片")

    def load_from_clipboard(self) -> None:
        clipboard = QGuiApplication.clipboard()
        mime = clipboard.mimeData()
        if mime is None:
            QMessageBox.information(self, "剪贴板为空", "当前剪贴板中没有检测到截图或图片文件。")
            return

        if mime.hasImage():
            img = clipboard.image()
            if not img.isNull():
                self._set_qimage(img, source_label="剪贴板截图")
                return

        if mime.hasUrls():
            for url in mime.urls():
                if url.isLocalFile():
                    path = Path(url.toLocalFile())
                    if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".bmp"}:
                        self._load_file_path(path)
                        return

        QMessageBox.information(
            self,
            "未检测到图片",
            "剪贴板中未找到排班表截图。\n请先使用微信截图（Alt+A）或系统截图（Win+Shift+S）截取排班表后再按 Ctrl+V。",
        )

    def load_from_file(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "选择排班表截图文件",
            "",
            "图片文件 (*.png *.jpg *.jpeg *.webp *.bmp)",
        )
        if file_path:
            self._load_file_path(Path(file_path))

    def _load_file_path(self, path: Path) -> None:
        if not path.exists():
            QMessageBox.warning(self, "文件不存在", f"找不到图片文件：{path}")
            return
        img = QImage(str(path))
        if img.isNull():
            QMessageBox.warning(self, "读取失败", f"无法解析该图片格式：{path.name}")
            return
        ext = path.suffix.lower()
        mime_map = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".bmp": "image/bmp",
        }
        raw_bytes = path.read_bytes()
        if ext in {".png", ".jpg", ".jpeg", ".webp"}:
            self._image_bytes = raw_bytes
            self._image_mime = mime_map[ext]
        else:
            self._image_bytes = qimage_to_png_bytes(img)
            self._image_mime = "image/png"
        self._render_pixmap(QPixmap.fromImage(img), f"{path.name} ({img.width()}×{img.height()})")

    def _set_qimage(self, img: QImage, source_label: str) -> None:
        try:
            self._image_bytes = qimage_to_png_bytes(img)
            self._image_mime = "image/png"
        except Exception as exc:
            QMessageBox.critical(self, "图片处理失败", str(exc))
            return
        self._render_pixmap(QPixmap.fromImage(img), f"{source_label} ({img.width()}×{img.height()})")

    def _render_pixmap(self, pixmap: QPixmap, meta_text: str) -> None:
        scaled = pixmap.scaled(
            620,
            320,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.lbl_preview.setPixmap(scaled)
        self.lbl_img_meta.setText(f"✅ 已载入：{meta_text}（{len(self._image_bytes) // 1024} KB）")

    def _on_start_recognize(self) -> None:
        if not self._image_bytes:
            QMessageBox.warning(self, "请先提供排班图", "请先按 Ctrl+V 粘贴排班截图，或选择本地图片文件！")
            return

        if not self.config.gemini_api_key.strip():
            QMessageBox.warning(
                self,
                "未配置 Gemini API Key",
                "当前尚未配置 Gemini API Key。\n请先在主界面点击【⚙️ 设置】填入 API Key，或使用主界面【+ 手动新增排班】功能。",
            )
            return

        ok, rows, err_msg = run_in_ai_thread(
            self,
            GeminiAIParser.parse_schedule_image,
            image_bytes=self._image_bytes,
            mime_type=self._image_mime,
            api_key=self.config.gemini_api_key,
            model_name=self.config.gemini_model,
            proxy_url=self.config.proxy_url,
            title="AI 识别排班表截图",
            message="正在智能识别中…（自动拆解合并单元格与排班时段）",
        )
        if not ok:
            if err_msg:
                QMessageBox.critical(self, "AI 识别排班图失败", err_msg)
            return

        if not rows:
            QMessageBox.information(self, "未识别到排班", "AI 未能从截图中提取到有效排班行，请检查截图是否清晰完整。")
            return

        chosen_date = self.date_edit.date().toString("yyyy-MM-dd")
        preview_dlg = SchedulePreviewClaimDialog(
            db=self.db,
            schedule_date=chosen_date,
            parsed_rows=rows,
            parent=self,
        )
        if preview_dlg.exec() == QDialog.DialogCode.Accepted:
            self.confirmed_rows = preview_dlg.confirmed_rows
            self.target_date = chosen_date
            self.replace_existing_date = preview_dlg.replace_existing_date
            self.accept()
