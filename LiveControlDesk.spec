# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 绿色便携文件夹版 (`--onedir` + `--noconsole`) 打包配置 (`LiveControlDesk.spec`)。

核心特性：
1. 生成 `dist/直播中控防错工作台/直播中控防错工作台.exe`（目录模式 `--onedir` + 无黑框 `console=False`）。
2. 显式收集 PySide6 `platforms`（确保纯净版 Win10 必含 `platforms/qwindows.dll`）、
   `imageformats`（确保支持剪贴板粘贴与本地导入 PNG/JPG/JPEG/WEBP/BMP/SVG 排班图）及 `styles`。
3. 显式剔除 `tkinter`、`matplotlib`、`numpy`、`pandas`、`scipy`、`grpc` 及未使用的重型 QtWebEngine/3D/QML 模块，
   大幅缩减安装包体积并加快 Windows 10 办公机冷启动速度。
"""

from pathlib import Path
from PyInstaller.utils.hooks.qt import get_qt_library_info

PROJECT_ROOT = Path(SPECPATH).resolve()

qt_info = get_qt_library_info("PySide6")
explicit_qt_plugins = []
for plugin_group in ("platforms", "imageformats", "styles"):
    for src_path, dst_dir in qt_info.collect_plugins(plugin_group):
        # 剔除 qpdf 图像插件以避免引入未使用的 Qt6Pdf 动态库
        if "qpdf" in Path(src_path).name.lower():
            continue
        explicit_qt_plugins.append((src_path, dst_dir))

EXCLUDED_MODULES = [
    # 科学计算与冗余 GUI 库
    "tkinter",
    "_tkinter",
    "matplotlib",
    "numpy",
    "pandas",
    "scipy",
    "PIL",
    "cv2",
    "torch",
    "tensorflow",
    # 重型 gRPC / Protobuf（本项目统一采用轻量 requests 直连 Gemini REST API）
    "grpc",
    "google",
    "protobuf",
    # 未使用的重型 PySide6 子模块（保留 QtCore / QtGui / QtWidgets）
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebChannel",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQml",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DExtras",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtDesigner",
    "PySide6.QtSql",
    "PySide6.QtTest",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtPositioning",
    "PySide6.QtBluetooth",
    "PySide6.QtNfc",
]

a = Analysis(
    [str(PROJECT_ROOT / "main.py")],
    pathex=[str(PROJECT_ROOT)],
    binaries=explicit_qt_plugins,
    datas=[],
    hiddenimports=[
        "sqlite3",
        "requests",
        "PySide6.QtCore",
        "PySide6.QtGui",
        "PySide6.QtWidgets",
        "PySide6.QtSvg",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDED_MODULES,
    noarchive=False,
    optimize=1,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,  # --onedir 目录模式关键开关
    name="直播中控防错工作台",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,  # 关闭 UPX 压缩，防止纯净版 Win10 杀毒软件误报或拖慢解压冷启动
    console=False,  # --noconsole 关闭黑框控制台
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="直播中控防错工作台",
)
