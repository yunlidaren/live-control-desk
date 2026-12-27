"""QThread 后台线程执行器与“正在智能识别中…”无阻塞加载弹窗。

确保所有 Gemini REST 请求（连接测试、排班表截图识别、微信聊天解析）全部在后台 QThread 中运行，
杜绝 Windows 10/11 主窗口卡死或“未响应”。
"""

from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class AIWorkerThread(QThread):
    """通用后台 AI 调用线程。"""

    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        task_fn: Callable[..., Any],
        *args: Any,
        parent: QWidget | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(parent)
        self._task_fn = task_fn
        self._args = args
        self._kwargs = kwargs

    def run(self) -> None:
        try:
            result = self._task_fn(*self._args, **self._kwargs)
            if not self.isInterruptionRequested():
                self.succeeded.emit(result)
        except Exception as exc:
            if not self.isInterruptionRequested():
                self.failed.emit(str(exc))


class AILoadingDialog(QDialog):
    """模态加载状态框：显示“正在智能识别中…”动态计时与取消按钮。"""

    def __init__(
        self,
        parent: QWidget | None = None,
        title: str = "AI 智能处理",
        message: str = "正在智能识别中，请稍候…",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setFixedSize(380, 145)
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.CustomizeWindowHint
            | Qt.WindowType.WindowTitleHint
        )

        self._elapsed_sec = 0
        self._base_message = message
        self.was_cancelled = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)

        self.lbl_status = QLabel(f"{self._base_message}（0s）")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setStyleSheet("font-size: 14px; font-weight: bold; color: #1E3A8A;")
        layout.addWidget(self.lbl_status)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)  # 无限循环忙碌条
        self.progress.setFixedHeight(16)
        layout.addWidget(self.progress)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.btn_cancel = QPushButton("取消等待")
        self.btn_cancel.clicked.connect(self._on_cancel)
        btn_row.addWidget(self.btn_cancel)
        layout.addLayout(btn_row)

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def _tick(self) -> None:
        self._elapsed_sec += 1
        self.lbl_status.setText(f"{self._base_message}（已等待 {self._elapsed_sec}s）")

    def _on_cancel(self) -> None:
        self.was_cancelled = True
        self._timer.stop()
        self.reject()

    def finish_ok(self) -> None:
        self._timer.stop()
        self.accept()


def run_in_ai_thread(
    parent: QWidget | None,
    task_fn: Callable[..., Any],
    *args: Any,
    title: str = "Gemini AI 智能识别",
    message: str = "正在智能识别中…",
    **kwargs: Any,
) -> tuple[bool, Any, str]:
    """在后台 `QThread` 中执行 `task_fn`，主界面弹出“正在智能识别中…”加载框。

    返回 `(ok, result, error_message)`。若用户主动取消，返回 `(False, None, "")`。
    """
    dialog = AILoadingDialog(parent=parent, title=title, message=message)
    worker = AIWorkerThread(task_fn, *args, parent=parent, **kwargs)

    outcome: dict[str, Any] = {"ok": False, "result": None, "error": ""}

    def _on_ok(res: Any) -> None:
        outcome["ok"] = True
        outcome["result"] = res
        dialog.finish_ok()

    def _on_err(err_msg: str) -> None:
        outcome["ok"] = False
        outcome["error"] = err_msg
        dialog.finish_ok()

    worker.succeeded.connect(_on_ok)
    worker.failed.connect(_on_err)
    worker.start()

    dialog.exec()

    if dialog.was_cancelled:
        worker.requestInterruption()
        # 不阻塞 UI，将仍在收尾的 worker 挂到父对象并在结束后自动释放
        worker.finished.connect(worker.deleteLater)
        return False, None, ""

    worker.wait(2000)
    worker.deleteLater()
    return bool(outcome["ok"]), outcome["result"], str(outcome["error"])
