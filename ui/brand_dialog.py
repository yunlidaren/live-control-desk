"""【品牌常驻档案库】管理弹窗与【纯手动新增排班】弹窗。

确保在未配置 Gemini API Key 或完全断网时，所有手动建档、手动排班能力 100% 流畅可用。
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QCompleter,
    QDateEdit,
    QDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.database import PALLET_PRESET_OPTIONS, SEND_LINK_OPTIONS, DatabaseManager
from core.time_utils import normalize_time_str


class BrandArchiveDialog(QDialog):
    """【品牌常驻档案库】增删改查弹窗。"""

    def __init__(self, db: DatabaseManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("📦 品牌常驻档案库（发链接 / 新老货盘 / 换绑高危预设）")
        self.resize(920, 560)
        self.changed = False
        self._brands: list[dict[str, Any]] = []
        self._build_ui()
        self._refresh_table()

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(14)

        # 左侧：品牌列表
        left = QVBoxLayout()
        search_row = QHBoxLayout()
        self.edt_search = QLineEdit()
        self.edt_search.setPlaceholderText("🔍 搜索品牌名或防错备注…")
        self.edt_search.textChanged.connect(self._refresh_table)
        btn_new = QPushButton("+ 新建品牌")
        btn_new.clicked.connect(self._clear_form)
        search_row.addWidget(self.edt_search, 1)
        search_row.addWidget(btn_new)
        left.addLayout(search_row)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["品牌名称", "换绑高危", "发链接预设", "新老货盘预设", "常用直播间"])
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._on_select_row)
        left.addWidget(self.table, 1)
        root.addLayout(left, 3)

        # 右侧：编辑表单
        right_group = QGroupBox("✏️ 品牌常驻防错档案编辑")
        form = QFormLayout(right_group)
        form.setSpacing(10)

        self.edt_brand_name = QLineEdit()
        self.edt_brand_name.setPlaceholderText("例如：珀莱雅 / 欧莱雅 / 薇诺娜")
        form.addRow("品牌名称*：", self.edt_brand_name)

        self.cmb_send_link = QComboBox()
        self.cmb_send_link.addItems(SEND_LINK_OPTIONS)
        self.cmb_send_link.setEditable(True)
        form.addRow("发链接要求：", self.cmb_send_link)

        self.cmb_pallet = QComboBox()
        self.cmb_pallet.addItems(PALLET_PRESET_OPTIONS)
        self.cmb_pallet.setEditable(True)
        form.addRow("新老货盘预设：", self.cmb_pallet)

        self.chk_high_risk = QCheckBox("⚠️ 标记为【换绑高危品牌】（导入排班时未扫号直接亮红灯预警）")
        self.chk_high_risk.setStyleSheet("color: #DC2626; font-weight: bold;")
        form.addRow("高危属性：", self.chk_high_risk)

        self.edt_default_room = QLineEdit()
        self.edt_default_room.setPlaceholderText("可选，例如：直播间1")
        form.addRow("常用直播间：", self.edt_default_room)

        self.edt_rebind_note = QPlainTextEdit()
        self.edt_rebind_note.setPlaceholderText("填写该品牌专属防错叮嘱（如：每次开播前必须找阿强重绑百应渠道号、必查1号链接库存等）")
        self.edt_rebind_note.setFixedHeight(120)
        form.addRow("换绑/防错备注：", self.edt_rebind_note)

        btn_bar = QHBoxLayout()
        self.btn_delete = QPushButton("🗑 删除该品牌")
        self.btn_delete.setProperty("role", "danger")
        self.btn_delete.clicked.connect(self._on_delete)
        self.btn_save = QPushButton("💾 保存品牌档案")
        self.btn_save.setProperty("role", "primary")
        self.btn_save.clicked.connect(self._on_save)
        btn_bar.addWidget(self.btn_delete)
        btn_bar.addStretch()
        btn_bar.addWidget(self.btn_save)
        form.addRow("", btn_bar)

        lbl_hint = QLabel(
            "说明：导入排班表或手动新增排班时，系统会自动匹配此处的品牌名：\n"
            "• 老品牌自动继承以上预设与换绑高危配置；\n"
            "• 新品牌会自动在此建立默认档案，方便后续补充。"
        )
        lbl_hint.setWordWrap(True)
        lbl_hint.setStyleSheet("color: #64748B; font-size: 12px; margin-top: 8px;")
        form.addRow(lbl_hint)

        root.addWidget(right_group, 2)

    def _refresh_table(self) -> None:
        self._brands = self.db.list_brands(self.edt_search.text())
        self.table.setRowCount(len(self._brands))
        for r, item in enumerate(self._brands):
            name_item = QTableWidgetItem(item["brand_name"])
            name_item.setData(Qt.ItemDataRole.UserRole, item["id"])
            risk_text = "🔴 高危" if item["rebind_high_risk"] else "常规"
            risk_item = QTableWidgetItem(risk_text)
            if item["rebind_high_risk"]:
                risk_item.setForeground(Qt.GlobalColor.red)
            self.table.setItem(r, 0, name_item)
            self.table.setItem(r, 1, risk_item)
            self.table.setItem(r, 2, QTableWidgetItem(item["send_link_mode"]))
            self.table.setItem(r, 3, QTableWidgetItem(item["pallet_preset"]))
            self.table.setItem(r, 4, QTableWidgetItem(item["default_room"]))

    def _on_select_row(self) -> None:
        row = self.table.currentRow()
        if row < 0 or row >= len(self._brands):
            return
        b = self._brands[row]
        self.edt_brand_name.setText(b["brand_name"])
        self.cmb_send_link.setCurrentText(b["send_link_mode"])
        self.cmb_pallet.setCurrentText(b["pallet_preset"])
        self.chk_high_risk.setChecked(bool(b["rebind_high_risk"]))
        self.edt_default_room.setText(b["default_room"])
        self.edt_rebind_note.setPlainText(b["rebind_note"])

    def _clear_form(self) -> None:
        self.table.clearSelection()
        self.edt_brand_name.clear()
        self.cmb_send_link.setCurrentIndex(0)
        self.cmb_pallet.setCurrentIndex(0)
        self.chk_high_risk.setChecked(False)
        self.edt_default_room.clear()
        self.edt_rebind_note.clear()
        self.edt_brand_name.setFocus()

    def _on_save(self) -> None:
        name = self.edt_brand_name.text().strip()
        if not name:
            QMessageBox.warning(self, "提示", "品牌名称不能为空！")
            return
        self.db.upsert_brand(
            brand_name=name,
            send_link_mode=self.cmb_send_link.currentText().strip() or SEND_LINK_OPTIONS[0],
            pallet_preset=self.cmb_pallet.currentText().strip() or PALLET_PRESET_OPTIONS[0],
            rebind_high_risk=self.chk_high_risk.isChecked(),
            rebind_note=self.edt_rebind_note.toPlainText().strip(),
            default_room=self.edt_default_room.text().strip(),
        )
        self.changed = True
        self._refresh_table()
        QMessageBox.information(self, "已保存", f"品牌【{name}】的常驻防错档案已保存！")

    def _on_delete(self) -> None:
        row = self.table.currentRow()
        if row < 0 or row >= len(self._brands):
            QMessageBox.information(self, "提示", "请先在左侧列表选中要删除的品牌。")
            return
        b = self._brands[row]
        ans = QMessageBox.question(
            self,
            "确认删除",
            f"确定要从常驻档案库删除品牌【{b['brand_name']}】吗？（不影响已生成的历史排班记录）",
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.db.delete_brand(int(b["id"]))
            self.changed = True
            self._clear_form()
            self._refresh_table()


class ManualScheduleDialog(QDialog):
    """纯手动新增排班场次弹窗（无需 AI / 离线可用）。"""

    def __init__(
        self,
        db: DatabaseManager,
        default_date: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("+ 手动新增直播排班")
        self.setMinimumWidth(460)
        self.result_row: dict[str, Any] | None = None
        self.selected_date: str = default_date
        self._build_ui(default_date)

    def _build_ui(self, default_date: str) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        form = QFormLayout()
        form.setSpacing(10)

        self.date_edit = QDateEdit()
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("yyyy-MM-dd")
        qd = QDate.fromString(default_date, "yyyy-MM-dd")
        self.date_edit.setDate(qd if qd.isValid() else QDate.currentDate())
        form.addRow("排班归属日期：", self.date_edit)

        self.cmb_room = QComboBox()
        self.cmb_room.setEditable(True)
        self.cmb_room.addItems([f"直播间{i}" for i in range(1, 8)] + ["出差1", "出差2"])
        form.addRow("直播间名称*：", self.cmb_room)

        self.edt_brand = QLineEdit()
        self.edt_brand.setPlaceholderText("输入品牌名称（自动匹配常驻档案库）")
        brand_names = [b["brand_name"] for b in self.db.list_brands()]
        if brand_names:
            completer = QCompleter(brand_names, self)
            completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
            completer.setFilterMode(Qt.MatchFlag.MatchContains)
            self.edt_brand.setCompleter(completer)
        form.addRow("品牌/商家名*：", self.edt_brand)

        time_row = QHBoxLayout()
        self.edt_start = QLineEdit("10:00")
        self.edt_start.setPlaceholderText("开始如 10:00")
        self.edt_end = QLineEdit("14:00")
        self.edt_end.setPlaceholderText("结束如 14:00 或 24:00")
        time_row.addWidget(self.edt_start)
        time_row.addWidget(QLabel("至"))
        time_row.addWidget(self.edt_end)
        form.addRow("直播时间段*：", time_row)

        self.edt_anchor = QLineEdit()
        self.edt_anchor.setPlaceholderText("可选，例如：小美")
        form.addRow("主播姓名：", self.edt_anchor)

        self.chk_mine = QCheckBox("✓ 归我负责（勾选后自动创建本地归档文件夹与配置 TXT）")
        self.chk_mine.setChecked(True)
        form.addRow("", self.chk_mine)

        self.chk_group = QCheckBox("已进微信对接群")
        self.chk_group.setChecked(False)
        form.addRow("", self.chk_group)

        root.addLayout(form)

        footer = QHBoxLayout()
        footer.addStretch()
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        btn_ok = QPushButton("✅ 确认添加")
        btn_ok.setProperty("role", "primary")
        btn_ok.clicked.connect(self._on_submit)
        footer.addWidget(btn_cancel)
        footer.addWidget(btn_ok)
        root.addLayout(footer)

    def _on_submit(self) -> None:
        room = self.cmb_room.currentText().strip()
        brand = self.edt_brand.text().strip()
        if not room or not brand:
            QMessageBox.warning(self, "缺少必填项", "请填写【直播间名称】与【品牌/商家名】！")
            return
        try:
            start_t = normalize_time_str(self.edt_start.text().strip())
            end_t = normalize_time_str(self.edt_end.text().strip())
        except ValueError as exc:
            QMessageBox.warning(self, "时间格式有误", str(exc))
            return

        self.selected_date = self.date_edit.date().toString("yyyy-MM-dd")
        self.result_row = {
            "room_name": room,
            "brand_name": brand,
            "start_time": start_t,
            "end_time": end_t,
            "anchor_name": self.edt_anchor.text().strip(),
            "is_mine": self.chk_mine.isChecked(),
            "in_group": self.chk_group.isChecked(),
        }
        self.accept()
