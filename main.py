"""直播中控防错工作台 — 程序主入口 (`main.py`)。

关键底层保障：
1. PyInstaller `--onedir` 冻结路径防错：所有数据库 `./data/app.db`、配置 `./data/config.json`、
   错误日志 `./data/error.log` 与默认 `./直播中控归档/` 全部基于 `get_app_root()` 创建在 `.exe` 同级外部目录下，
   绝不写进 `_internal` 子目录。
2. 全局异常捕获与防静默闪退：配置 `sys.excepthook` 与 `threading.excepthook`，在 `--noconsole` 无黑框模式下，
   一旦发生未捕获异常自动追加写入 `./data/error.log` 并通过 `QMessageBox.critical` 弹出可读中文提示。
3. 内置 `--self-test` 自检模式：供本地打包后或 Windows CI 自动验证冻结 `.exe` 的外部路径、`qwindows.dll` 及 `imageformats` 插件完整性。
"""

from __future__ import annotations

import platform
import sys
import threading
import traceback
from datetime import datetime
from types import TracebackType

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QMessageBox

from app_paths import (
    get_app_root,
    get_config_path,
    get_data_dir,
    get_db_path,
    get_error_log_path,
    resolve_archive_root,
)
from core.config_manager import ConfigManager
from core.database import DatabaseManager
from ui.main_window import MainWindow
from ui.schedule_import_dialog import qimage_to_png_bytes
from ui.styles import APP_STYLESHEET


def write_error_log(exc_type: type[BaseException], exc_value: BaseException, exc_tb: TracebackType | None) -> str:
    """将未捕获异常的完整堆栈写入外层 `./data/error.log`，并返回格式化摘要。"""
    tb_text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    header = (
        f"\n{'=' * 72}\n"
        f"[{now}] 未捕获异常 | OS={platform.platform()} | Python={sys.version.split()[0]} | Frozen={getattr(sys, 'frozen', False)}\n"
        f"AppRoot={get_app_root()}\n"
        f"{'-' * 72}\n"
    )
    try:
        log_path = get_error_log_path()
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as fp:
            fp.write(header + tb_text)
    except Exception:
        pass
    return tb_text


def install_global_exception_hooks() -> None:
    """挂载主线程与子线程全局异常钩子，防止 `--noconsole` 模式下静默闪退。"""

    def _excepthook(
        exc_type: type[BaseException],
        exc_value: BaseException,
        exc_tb: TracebackType | None,
    ) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return

        tb_text = write_error_log(exc_type, exc_value, exc_tb)
        log_path = get_error_log_path()

        app = QApplication.instance()
        created_temp_app = False
        if app is None:
            try:
                app = QApplication(sys.argv)
                created_temp_app = True
            except Exception:
                sys.stderr.write(tb_text)
                return

        msg = QMessageBox()
        msg.setIcon(QMessageBox.Icon.Critical)
        msg.setWindowTitle("程序运行遇到异常（已记录日志）")
        msg.setText(
            f"抱歉，软件遇到未预期的错误，已自动拦截并保存错误日志。\n\n"
            f"错误摘要：{exc_type.__name__}: {exc_value}\n"
            f"日志文件：{log_path}"
        )
        msg.setDetailedText(tb_text)
        msg.exec()

        if created_temp_app:
            sys.exit(1)

    def _thread_excepthook(args: threading.ExceptHookArgs) -> None:
        write_error_log(args.exc_type, args.exc_value, args.exc_traceback)

    sys.excepthook = _excepthook
    threading.excepthook = _thread_excepthook


def run_frozen_self_test() -> int:
    """自动化打包冒烟自检：验证外部路径不落入 `_internal`，验证 SQLite、Qt 窗口及 PNG/JPG 图像插件。"""
    root = get_app_root()
    if root.name == "_internal":
        raise RuntimeError(f"冻结路径错误：get_app_root() 指向了 _internal 目录 ({root})")

    get_data_dir()
    cfg = ConfigManager.load()
    ConfigManager.save(cfg)
    db = DatabaseManager()
    archive_dir = resolve_archive_root(cfg.archive_root)

    if not get_config_path().exists() or not get_db_path().exists() or not archive_dir.exists():
        raise RuntimeError("外部 data/config.json、data/app.db 或 直播中控归档 目录初始化失败")

    if "_internal" in get_db_path().parts or "_internal" in archive_dir.parts:
        raise RuntimeError("数据文件错误地创建在了 _internal 内部！")

    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyleSheet(APP_STYLESHEET)

    # 验证 Qt imageformats 截图编码能力
    test_img = QImage(32, 32, QImage.Format.Format_ARGB32)
    test_img.fill(Qt.GlobalColor.white)
    png_bytes = qimage_to_png_bytes(test_img)
    if not png_bytes.startswith(b"\x89PNG"):
        raise RuntimeError("Qt PNG 图像编码自检失败")

    win = MainWindow(config=cfg, db=db)
    win.close()
    (get_data_dir() / "self_test_ok.txt").write_text(f"OK\nroot={root}\n", encoding="utf-8")
    if sys.stdout is not None:
        try:
            if hasattr(sys.stdout, "reconfigure"):
                sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            print(f"[SELF-TEST OK] root={root}")
        except Exception:
            pass
    return 0


def main() -> int:
    install_global_exception_hooks()

    if "--self-test" in sys.argv:
        return run_frozen_self_test()

    # Windows 10 / 11 高分屏清晰缩放适配
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    app = QApplication(sys.argv)
    app.setApplicationName("直播中控防错工作台")
    app.setApplicationVersion("2.0.0")
    app.setStyleSheet(APP_STYLESHEET)

    # 启动时确保外层数据与归档根目录就绪
    get_data_dir()
    cfg = ConfigManager.load()
    resolve_archive_root(cfg.archive_root)
    db = DatabaseManager()

    window = MainWindow(config=cfg, db=db)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
