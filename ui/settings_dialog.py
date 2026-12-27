"""`⚙️ 设置` 面板对话框 (`ui/settings_dialog.py`)。

包含：
1. Gemini API Key 输入框（密码掩码显示 + 显隐切换，本地持久化至 `./data/config.json`）
2. 模型名称输入框（默认 `gemini-2.5-flash`，允许自由修改为其他可用模型）
3. 网络代理地址（可选，如 `http://127.0.0.1:7890`，留空读取系统代理或直连）
4. `[测试 API 连接]` 按钮（通过 QThread 后台验证 Key 与网络连通性，明确提示成功或错误原因）
5. 本地归档根目录配置（默认 `./直播中控归档`）
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app_paths import get_app_root, get_config_path
from core.config_manager import DEFAULT_GEMINI_MODEL, AppConfig, ConfigManager
from services.ai_parser import GeminiAIParser
from ui.workers import run_in_ai_thread


class SettingsDialog(QDialog):
    """系统与 Gemini AI 接口设置弹窗。"""

    def __init__(self, config: AppConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("⚙️ 系统与 Gemini AI 设置")
        self.setMinimumWidth(560)
        self._config = config
        self._build_ui()
        self._load_values()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(14)

        # 1. Gemini API 与网络代理组
        ai_group = QGroupBox("🤖 Google Gemini REST API 配置（轻量 HTTP 直连，无重型依赖）")
        ai_form = QFormLayout(ai_group)
        ai_form.setSpacing(10)

        key_row = QHBoxLayout()
        self.edt_api_key = QLineEdit()
        self.edt_api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.edt_api_key.setPlaceholderText("粘贴 Google AI Studio 获取的 Gemini API Key（未配置时纯手动功能仍正常可用）")
        self.btn_toggle_key = QPushButton("👁 显示")
        self.btn_toggle_key.setFixedWidth(72)
        self.btn_toggle_key.clicked.connect(self._toggle_key_echo)
        key_row.addWidget(self.edt_api_key, 1)
        key_row.addWidget(self.btn_toggle_key)
        ai_form.addRow("Gemini API Key：", key_row)

        self.edt_model = QLineEdit()
        self.edt_model.setPlaceholderText(f"默认 {DEFAULT_GEMINI_MODEL}（可改为 gemini-2.5-pro 等）")
        ai_form.addRow("模型名称：", self.edt_model)

        self.edt_proxy = QLineEdit()
        self.edt_proxy.setPlaceholderText("可选，例如 http://127.0.0.1:7890（留空则读取系统环境变量代理或直连）")
        ai_form.addRow("网络代理地址：", self.edt_proxy)

        test_row = QHBoxLayout()
        self.btn_test_api = QPushButton("🔌 测试 API 连接")
        self.btn_test_api.setProperty("role", "ai")
        self.btn_test_api.clicked.connect(self._on_test_connection)
        lbl_tip = QLabel("提示：配置将加密掩码展示并持久化保存在外层 ./data/config.json")
        lbl_tip.setStyleSheet("color: #64748B; font-size: 12px;")
        test_row.addWidget(self.btn_test_api)
        test_row.addWidget(lbl_tip, 1)
        ai_form.addRow("", test_row)

        root.addWidget(ai_group)

        # 2. 本地归档与工作台选项
        local_group = QGroupBox("📂 本地文件归档与中控偏好")
        local_form = QFormLayout(local_group)
        local_form.setSpacing(10)

        archive_row = QHBoxLayout()
        self.edt_archive_root = QLineEdit()
        self.edt_archive_root.setPlaceholderText("./直播中控归档")
        btn_browse = QPushButton("选择目录…")
        btn_browse.clicked.connect(self._browse_archive_dir)
        archive_row.addWidget(self.edt_archive_root, 1)
        archive_row.addWidget(btn_browse)
        local_form.addRow("本地归档目录：", archive_row)

        self.edt_operator = QLineEdit()
        self.edt_operator.setPlaceholderText("例如：中控小王")
        local_form.addRow("中控台昵称：", self.edt_operator)

        lbl_path_info = QLabel(f"当前软件外部根目录：{get_app_root()}\n配置文件路径：{get_config_path()}")
        lbl_path_info.setWordWrap(True)
        lbl_path_info.setStyleSheet("color: #64748B; font-size: 11px;")
        local_form.addRow("便携版路径：", lbl_path_info)

        root.addWidget(local_group)

        # 底部操作栏
        footer = QHBoxLayout()
        footer.addStretch()
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        self.btn_save = QPushButton("💾 保存设置")
        self.btn_save.setProperty("role", "primary")
        self.btn_save.clicked.connect(self._on_save)
        footer.addWidget(btn_cancel)
        footer.addWidget(self.btn_save)
        root.addLayout(footer)

    def _load_values(self) -> None:
        self.edt_api_key.setText(self._config.gemini_api_key)
        self.edt_model.setText(self._config.gemini_model or DEFAULT_GEMINI_MODEL)
        self.edt_proxy.setText(self._config.proxy_url)
        self.edt_archive_root.setText(self._config.archive_root or "./直播中控归档")
        self.edt_operator.setText(self._config.operator_name or "中控台")

    def _toggle_key_echo(self) -> None:
        if self.edt_api_key.echoMode() == QLineEdit.EchoMode.Password:
            self.edt_api_key.setEchoMode(QLineEdit.EchoMode.Normal)
            self.btn_toggle_key.setText("🙈 隐藏")
        else:
            self.edt_api_key.setEchoMode(QLineEdit.EchoMode.Password)
            self.btn_toggle_key.setText("👁 显示")

    def _browse_archive_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self,
            "选择直播中控归档总目录",
            str(get_app_root()),
        )
        if not chosen:
            return
        chosen_path = Path(chosen).resolve()
        app_root = get_app_root()
        try:
            rel = chosen_path.relative_to(app_root)
            self.edt_archive_root.setText(f"./{rel.as_posix()}" if str(rel) != "." else "./直播中控归档")
        except ValueError:
            self.edt_archive_root.setText(str(chosen_path))

    def _on_test_connection(self) -> None:
        api_key = self.edt_api_key.text().strip()
        model_name = self.edt_model.text().strip() or DEFAULT_GEMINI_MODEL
        proxy_url = self.edt_proxy.text().strip()

        if not api_key:
            QMessageBox.warning(
                self,
                "未填写 API Key",
                "请先在输入框中填入 Gemini API Key 后再点击测试。\n\n（若暂不使用 AI 功能，可直接关闭设置，所有手动排班与本地归档功能均正常可用。）",
            )
            return

        ok, result, err_msg = run_in_ai_thread(
            self,
            GeminiAIParser.test_connection,
            api_key=api_key,
            model_name=model_name,
            proxy_url=proxy_url,
            title="测试 Gemini API 连接",
            message="正在智能识别中…（验证 API Key 与代理网络连通性）",
        )
        if ok and isinstance(result, dict):
            QMessageBox.information(
                self,
                "✅ API 连接测试成功",
                f"Gemini REST 接口连接畅通！\n\n"
                f"• 当前模型：{result.get('model')}\n"
                f"• 响应耗时：{result.get('latency_ms')} ms\n"
                f"• 模型回复：{result.get('reply')}\n"
                f"• 代理配置：{proxy_url or '系统默认 / 直连'}",
            )
        elif err_msg:
            QMessageBox.critical(
                self,
                "❌ API 连接测试失败",
                err_msg,
            )

    def _on_save(self) -> None:
        self._config.gemini_api_key = self.edt_api_key.text().strip()
        self._config.gemini_model = self.edt_model.text().strip() or DEFAULT_GEMINI_MODEL
        self._config.proxy_url = self.edt_proxy.text().strip()
        self._config.archive_root = self.edt_archive_root.text().strip() or "./直播中控归档"
        self._config.operator_name = self.edt_operator.text().strip() or "中控台"
        ConfigManager.save(self._config)
        self.accept()

    @property
    def updated_config(self) -> AppConfig:
        return self._config
