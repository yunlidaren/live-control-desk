"""功能 2：粘贴微信零散聊天记录 → AI 自动拆解归入对应栏位 (`ui/chat_parse_dialog.py`)。

【关键防呆交互】写入前左右对照确认框：
- 左侧：粘贴甲方在微信群发来的多段乱序原文 + 目标场次选择器 + `[开始 AI 智能拆解]`；
- 右侧：结构化展示并允许直接微调：
  1) 【链接与秒杀列表】（序号、商品名、商品ID、秒杀价/时间/库存限购说明）
  2) 【福袋规则】（奖品名、口令或参与条件、时长、份数/备注）
  3) 【直播话术 / 临时叮嘱】
- 底部：提供 `追加到现有内容` 或 `覆盖现有内容` 单选切换；
- 点击 `[确认填入]` 后返回确认结构，由主界面立即更新卡片数据并同步写入 `本场配置总表.txt` 与 `本场直播话术.txt`。
"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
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
    QRadioButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from PySide6.QtCore import Qt

from core.config_manager import AppConfig
from services.ai_parser import GeminiAIParser
from ui.workers import run_in_ai_thread


def merge_chat_data_into_schedule(
    existing_schedule: dict[str, Any],
    parsed_data: dict[str, Any],
    mode: str = "append",
) -> dict[str, Any]:
    """根据 `append`（追加）或 `overwrite`（覆盖）模式合并链接、福袋与话术。"""
    new_links: list[dict[str, Any]] = list(parsed_data.get("links") or [])
    new_bag: dict[str, Any] = dict(parsed_data.get("lucky_bag") or {})
    new_script: str = str(parsed_data.get("live_script") or "").strip()

    if mode == "overwrite":
        return {
            "links": new_links,
            "lucky_bag": {
                "prize": str(new_bag.get("prize", "") or "").strip(),
                "condition": str(new_bag.get("condition", "") or "").strip(),
                "duration": str(new_bag.get("duration", "") or "").strip(),
                "count": str(new_bag.get("count", "") or "").strip(),
            },
            "live_script": new_script,
        }

    # 追加模式（默认）：保留现有内容并智能增量追加非空字段
    old_links: list[dict[str, Any]] = list(existing_schedule.get("links") or [])
    merged_links = list(old_links)
    max_seq = max([int(x.get("seq") or 0) for x in merged_links] or [0])
    for item in new_links:
        copied = dict(item)
        if not copied.get("seq") or any(int(x.get("seq") or 0) == int(copied["seq"]) for x in merged_links):
            max_seq += 1
            copied["seq"] = max_seq
        else:
            max_seq = max(max_seq, int(copied["seq"]))
        merged_links.append(copied)

    old_bag: dict[str, Any] = dict(existing_schedule.get("lucky_bag") or {})
    merged_bag: dict[str, Any] = {}
    for k in ("prize", "condition", "duration", "count"):
        ov = str(old_bag.get(k, "") or "").strip()
        nv = str(new_bag.get(k, "") or "").strip()
        if ov and nv and nv not in ov:
            merged_bag[k] = f"{ov}；{nv}"
        else:
            merged_bag[k] = ov or nv

    old_script = str(existing_schedule.get("live_script") or "").strip()
    if old_script and new_script and new_script not in old_script:
        merged_script = f"{old_script}\n\n【追加话术/叮嘱】\n{new_script}"
    else:
        merged_script = old_script or new_script

    return {
        "links": merged_links,
        "lucky_bag": merged_bag,
        "live_script": merged_script,
    }


class ChatParseConfirmDialog(QDialog):
    """微信聊天记录 AI 结构化解析与写入前左右对照确认弹窗。"""

    def __init__(
        self,
        config: AppConfig,
        schedules: list[dict[str, Any]],
        selected_schedule_id: int | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self._schedules = schedules
        self.target_schedule_id: int | None = selected_schedule_id
        self.confirmed_payload: dict[str, Any] | None = None
        self.write_mode: str = "append"

        self.setWindowTitle("💬 AI 解析微信群聊天记录 — 左右对照二次确认")
        self.resize(1120, 680)
        self._build_ui(selected_schedule_id)

    def _build_ui(self, selected_schedule_id: int | None) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        # 顶部：目标场次选择栏
        top_bar = QHBoxLayout()
        top_bar.addWidget(QLabel("🎯 填入目标场次："))
        self.cmb_target = QComboBox()
        self.cmb_target.setMinimumWidth(420)
        selected_idx = 0
        for idx, s in enumerate(self._schedules):
            label = (
                f"[{s['schedule_date']}] {s['room_name']} | {s['start_time']}-{s['end_time']} | "
                f"{s['brand_name']}（主播：{s.get('anchor_name') or '待定'}）"
            )
            self.cmb_target.addItem(label, int(s["id"]))
            if selected_schedule_id is not None and int(s["id"]) == int(selected_schedule_id):
                selected_idx = idx
        if self._schedules:
            self.cmb_target.setCurrentIndex(selected_idx)
        top_bar.addWidget(self.cmb_target, 1)
        root.addLayout(top_bar)

        # 中部：左右对照分栏
        splitter = QSplitter(Qt.Orientation.Horizontal)

        # --- 左侧：微信群乱序原文输入区 ---
        left_widget = QGroupBox("📥 左侧：粘贴甲方微信群原始聊天记录")
        left_layout = QVBoxLayout(left_widget)
        self.edt_raw_chat = QPlainTextEdit()
        self.edt_raw_chat.setPlaceholderText(
            "在此直接粘贴微信群里甲方发来的多段乱序消息，例如：\n\n"
            "运营小陈：\n"
            "今晚1号链接上洁面慕斯 ID：36891029384712，20:00整点开秒杀 39.9 拍一发三，限量200单每人限拍2件！\n"
            "3号品修护面霜 36891099881122 日常199直播间改价129。\n"
            "开播先挂个10分钟福袋，奖品送正装喷雾3瓶，口令：秋冬水润，一共发2轮。\n"
            "另外提醒主播千万别提‘消炎、根治敏感’等医疗违禁词，主推双十一同款买赠机制！"
        )
        left_layout.addWidget(self.edt_raw_chat, 1)

        left_btns = QHBoxLayout()
        btn_clear_raw = QPushButton("清空原文")
        btn_clear_raw.clicked.connect(self.edt_raw_chat.clear)
        self.btn_parse = QPushButton("🤖 开始 AI 智能拆解 →")
        self.btn_parse.setProperty("role", "ai")
        self.btn_parse.clicked.connect(self._on_run_ai_parse)
        left_btns.addWidget(btn_clear_raw)
        left_btns.addStretch()
        left_btns.addWidget(self.btn_parse)
        left_layout.addLayout(left_btns)
        splitter.addWidget(left_widget)

        # --- 右侧：结构化预览与人工微调区 ---
        right_widget = QGroupBox("✅ 右侧：AI 拆解预览与人工微调（确认无误后再写入）")
        right_layout = QVBoxLayout(right_widget)
        right_layout.setSpacing(8)

        # 1) 链接与秒杀列表
        link_header = QHBoxLayout()
        link_header.addWidget(QLabel("🔗 【链接与秒杀列表】（双击可微调）："))
        link_header.addStretch()
        btn_add_link = QPushButton("+ 添加链接行")
        btn_add_link.clicked.connect(lambda: self._append_link_row({}))
        btn_del_link = QPushButton("删除选中行")
        btn_del_link.setProperty("role", "danger")
        btn_del_link.clicked.connect(self._remove_selected_link_row)
        link_header.addWidget(btn_add_link)
        link_header.addWidget(btn_del_link)
        right_layout.addLayout(link_header)

        self.tbl_links = QTableWidget(0, 4)
        self.tbl_links.setHorizontalHeaderLabels(["序号", "商品名称", "商品 ID", "秒杀价 / 时间 / 库存限购说明"])
        self.tbl_links.setAlternatingRowColors(True)
        lh = self.tbl_links.horizontalHeader()
        lh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        lh.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        lh.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        lh.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.tbl_links.setColumnWidth(1, 145)
        self.tbl_links.setColumnWidth(2, 145)
        right_layout.addWidget(self.tbl_links, 2)

        # 2) 福袋规则
        bag_box = QGroupBox("🎁 【福袋规则】")
        bag_form = QFormLayout(bag_box)
        bag_form.setSpacing(6)
        self.edt_bag_prize = QLineEdit()
        self.edt_bag_prize.setPlaceholderText("奖品名称（未提及则留空）")
        self.edt_bag_cond = QLineEdit()
        self.edt_bag_cond.setPlaceholderText("口令或参与条件")
        bag_sub_row = QHBoxLayout()
        self.edt_bag_duration = QLineEdit()
        self.edt_bag_duration.setPlaceholderText("时长（如 10分钟）")
        self.edt_bag_count = QLineEdit()
        self.edt_bag_count.setPlaceholderText("份数 / 轮次备注")
        bag_sub_row.addWidget(self.edt_bag_duration)
        bag_sub_row.addWidget(QLabel("份数/备注："))
        bag_sub_row.addWidget(self.edt_bag_count)
        bag_form.addRow("奖品名称：", self.edt_bag_prize)
        bag_form.addRow("口令/条件：", self.edt_bag_cond)
        bag_form.addRow("发放时长：", bag_sub_row)
        right_layout.addWidget(bag_box)

        # 3) 直播话术
        right_layout.addWidget(QLabel("🎙️ 【直播话术与临时叮嘱】："))
        self.edt_script = QPlainTextEdit()
        self.edt_script.setPlaceholderText("提取出的直播口播话术或甲方临时叮嘱正文（支持手动编辑）")
        right_layout.addWidget(self.edt_script, 2)

        splitter.addWidget(right_widget)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 6)
        root.addWidget(splitter, 1)

        # 底部：写入方式单选 + 确认填入
        footer = QHBoxLayout()
        footer.addWidget(QLabel("写入策略："))
        self.rb_append = QRadioButton("追加到现有内容（推荐，不覆盖已录链接与话术）")
        self.rb_overwrite = QRadioButton("覆盖现有内容")
        self.rb_append.setChecked(True)
        mode_group = QButtonGroup(self)
        mode_group.addButton(self.rb_append)
        mode_group.addButton(self.rb_overwrite)

        footer.addWidget(self.rb_append)
        footer.addWidget(self.rb_overwrite)
        footer.addStretch()

        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        self.btn_confirm = QPushButton("✅ 确认填入并立即同步本地 TXT")
        self.btn_confirm.setProperty("role", "success")
        self.btn_confirm.clicked.connect(self._on_confirm_write)
        footer.addWidget(btn_cancel)
        footer.addWidget(self.btn_confirm)
        root.addLayout(footer)

    def _on_run_ai_parse(self) -> None:
        raw_text = self.edt_raw_chat.toPlainText().strip()
        if not raw_text:
            QMessageBox.warning(self, "内容为空", "请先在左侧输入框粘贴微信群聊天记录文本！")
            return

        if not self.config.gemini_api_key.strip():
            QMessageBox.warning(
                self,
                "未配置 Gemini API Key",
                "当前尚未配置 Gemini API Key！\n请先在【⚙️ 设置】中配置 API Key；您也可以直接在右侧表格手动录入后点击【确认填入】。",
            )
            return

        ok, parsed, err_msg = run_in_ai_thread(
            self,
            GeminiAIParser.parse_wechat_chat,
            chat_text=raw_text,
            api_key=self.config.gemini_api_key,
            model_name=self.config.gemini_model,
            proxy_url=self.config.proxy_url,
            title="AI 拆解微信聊天记录",
            message="正在智能识别中…（提取商品链接ID、秒杀机制、福袋与直播话术）",
        )
        if not ok:
            if err_msg:
                QMessageBox.critical(self, "AI 解析失败", err_msg)
            return

        if isinstance(parsed, dict):
            self.populate_preview(parsed)

    def populate_preview(self, parsed: dict[str, Any]) -> None:
        """将结构化字典渲染到右侧对照编辑区。"""
        self.tbl_links.setRowCount(0)
        for item in parsed.get("links") or []:
            self._append_link_row(item)

        bag = parsed.get("lucky_bag") or {}
        self.edt_bag_prize.setText(str(bag.get("prize", "") or ""))
        self.edt_bag_cond.setText(str(bag.get("condition", "") or ""))
        self.edt_bag_duration.setText(str(bag.get("duration", "") or ""))
        self.edt_bag_count.setText(str(bag.get("count", "") or ""))

        self.edt_script.setPlainText(str(parsed.get("live_script", "") or ""))

    def _append_link_row(self, item: dict[str, Any]) -> None:
        r = self.tbl_links.rowCount()
        self.tbl_links.insertRow(r)
        seq_val = str(item.get("seq") or (r + 1))
        self.tbl_links.setItem(r, 0, QTableWidgetItem(seq_val))
        self.tbl_links.setItem(r, 1, QTableWidgetItem(str(item.get("name", "") or "")))
        self.tbl_links.setItem(r, 2, QTableWidgetItem(str(item.get("product_id", "") or "")))
        self.tbl_links.setItem(r, 3, QTableWidgetItem(str(item.get("flash_rule", "") or "")))

    def _remove_selected_link_row(self) -> None:
        row = self.tbl_links.currentRow()
        if row >= 0:
            self.tbl_links.removeRow(row)

    def collect_preview_payload(self) -> dict[str, Any]:
        """从右侧对照区收集用户确认/微调后的结构化数据。"""
        links: list[dict[str, Any]] = []
        for r in range(self.tbl_links.rowCount()):
            seq_raw = (self.tbl_links.item(r, 0).text() if self.tbl_links.item(r, 0) else "").strip()
            name = (self.tbl_links.item(r, 1).text() if self.tbl_links.item(r, 1) else "").strip()
            pid = (self.tbl_links.item(r, 2).text() if self.tbl_links.item(r, 2) else "").strip()
            rule = (self.tbl_links.item(r, 3).text() if self.tbl_links.item(r, 3) else "").strip()
            if not (name or pid or rule):
                continue
            try:
                seq = int(seq_raw)
            except ValueError:
                seq = r + 1
            links.append(
                {
                    "seq": seq,
                    "name": name,
                    "product_id": pid,
                    "flash_rule": rule,
                }
            )

        lucky_bag = {
            "prize": self.edt_bag_prize.text().strip(),
            "condition": self.edt_bag_cond.text().strip(),
            "duration": self.edt_bag_duration.text().strip(),
            "count": self.edt_bag_count.text().strip(),
        }
        live_script = self.edt_script.toPlainText().strip()
        return {
            "links": links,
            "lucky_bag": lucky_bag,
            "live_script": live_script,
        }

    def _on_confirm_write(self) -> None:
        if self.cmb_target.count() == 0:
            QMessageBox.warning(self, "无目标场次", "当前日期还没有排班场次，请先导入或手动新增排班后再填入。")
            return
        payload = self.collect_preview_payload()
        has_any = (
            bool(payload["links"])
            or any(payload["lucky_bag"].values())
            or bool(payload["live_script"])
        )
        if not has_any and self.rb_append.isChecked():
            QMessageBox.warning(
                self,
                "无有效拆解内容",
                "右侧对照区当前没有任何链接、福袋或话术内容。\n请先点击左侧【🤖 开始 AI 智能拆解】或手动填写右侧栏位！",
            )
            return

        self.target_schedule_id = int(self.cmb_target.currentData())
        self.confirmed_payload = payload
        self.write_mode = "overwrite" if self.rb_overwrite.isChecked() else "append"
        self.accept()
