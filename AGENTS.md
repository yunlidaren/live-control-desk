# AGENTS.md — 直播中控防错工作台 (LiveControlDesk) 本地交接与开发规范

本文件由云端 Remote Agent 自动生成并随仓库同步，本地 **Antigravity App / CLI / IDE** 打开本仓库时会自动加载此上下文，实现零信息丢失的无缝交接。

---

## 1. 当前项目进度快照（已完成 v2.0）

- **仓库地址**：`https://github.com/yunlidaren/live-control-desk`
- **已完成模块**：
  1. **第一阶段核心防错底座（无 API Key / 断网 100% 纯手动可用）**：
     - [`core/database.py`](core/database.py)：SQLite 持久化（`./data/app.db`），含 `brands`（品牌常驻档案库：发链接预设、新老货盘预设、换绑高危标记与备注）与 `schedules`（每日排班与本场链接/福袋/话术配置）。
     - [`core/time_utils.py`](core/time_utils.py)：安全解析 `24:00`、`23:59`、全角冒号与跨零点时间段，严禁直接对 `24:00` 使用 `datetime.strptime` 导致崩溃。
     - [`services/schedule_engine.py`](services/schedule_engine.py)：品牌常驻档案自动匹配继承、**同房间同品牌连播合并引擎**、**扫号红绿灯计算引擎**（🔴高危 / 🟡待办 / 🟢就绪）。
     - [`services/archive_service.py`](services/archive_service.py)：为勾选 `归我负责` 的场次在 `./直播中控归档/` 下自动创建目录，并实时同步写入 `本场配置总表.txt` 与 `本场直播话术.txt`（已做 Windows 非法文件名字符清洗）。
  2. **第二阶段 Part 1（Gemini 官方 REST API 与二次确认防呆弹窗）**：
     - [`services/ai_parser.py`](services/ai_parser.py)：纯轻量 `requests` HTTPS 调用 `generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent`，**零 gRPC / Protobuf 依赖**，支持自定义 HTTP/SOCKS 代理或系统环境变量代理。
     - [`ui/settings_dialog.py`](ui/settings_dialog.py)：`⚙️ 设置` 面板（密码掩码 API Key、默认模型 `gemini-2.5-flash`、可选代理地址、`QThread` 后台 `[测试 API 连接]`）。
     - [`ui/schedule_import_dialog.py`](ui/schedule_import_dialog.py)：`[📸 AI 导入排班图]`（支持 `Ctrl+V` 剪贴板粘贴截图、拖拽、选本地图、选归属日期）+ **导入前可编辑预览与按直播间一键认领弹窗**。
     - [`ui/chat_parse_dialog.py`](ui/chat_parse_dialog.py)：`[💬 AI 解析聊天文本]`（拆解 `links` / `lucky_bag` / `live_script`）+ **左右对照微调确认框**（支持 `追加到现有内容` / `覆盖现有内容`）。
  3. **第二阶段 Part 2（Win10 64位 / Win11 免安装绿色便携版加固与打包）**：
     - [`app_paths.py`](app_paths.py)：`get_app_root()` 严格区分 `sys.frozen` 与源码运行，确保 `./data/` 与 `./直播中控归档/` 始终位于 `.exe` 同级外部目录，绝不写入 `_internal`。
     - [`main.py`](main.py)：配置 `sys.excepthook` 与 `threading.excepthook`，`--noconsole` 下未捕获异常自动落盘 `./data/error.log` 并通过 `QMessageBox.critical` 弹窗提示；支持 `--self-test` 冻结态自检。
     - [`LiveControlDesk.spec`](LiveControlDesk.spec) / [`build.py`](build.py) / [`build_win10_portable.bat`](build_win10_portable.bat) / [`.github/workflows/build-windows-portable.yml`](.github/workflows/build-windows-portable.yml)：显式收集 `platforms/qwindows.dll` 与 `imageformats`，剔除冗余科学计算及 WebEngine 库。

---

## 2. 本地 Windows 开发、运行与打包命令

在本地 Windows 电脑接手后，可直接通过以下命令启动原生桌面窗口或打包：

```powershell
# 1. 安装纯净依赖（推荐 Python 3.10 ~ 3.12 64位；为兼顾旧版 Win10 建议使用 PySide6 6.8.x LTS）
python -m pip install -r requirements.txt

# 2. 直接在本地桌面弹出 GUI 运行调试
python main.py

# 3. 运行全量自动化单元测试
python -m unittest discover -s tests -p "test_*.py" -v

# 4. 在本地 Windows 一键构建免安装绿色版 dist\直播中控防错工作台\
.\build_win10_portable.bat
```

---

## 3. 架构红线（后续迭代务必遵守）

1. **外部路径铁律**：任何新增的持久化文件、日志、导出目录必须基于 `app_paths.get_app_root()` 创建在 `.exe` 外层目录，严禁使用裸 `Path(__file__).parent` 导致冻结后写进 `_internal`。
2. **时间边界铁律**：涉及排班时间解析或比较必须调用 `core/time_utils.py`，确保 `24:00` 与 `23:59` 永不触发 `ValueError`。
3. **纯净依赖铁律**：严禁引入 `google-generativeai` / `grpcio` / `protobuf` / `pandas` / `numpy` 等重型库，AI 调用统一走 `services/ai_parser.py` 的 `requests` REST 接口，所有网络请求必须放在 `QThread`（见 `ui/workers.py`）中执行。

---

## 4. 待讨论/可扩展的下一阶段方向（Backlog）

- **主动式后台倒计时与系统托盘提醒**（上次对话已探讨）：
  - 使用 `QTimer`（如每 30 秒巡检当日勾选了 `归我负责` 的排班）+ `QSystemTrayIcon`（Windows 右下角系统托盘驻留与气泡通知）+ 声音提醒（`QApplication.beep()` 或 Windows `winsound`）：
  - 在**开播前 30 分钟 / 15 分钟 / 5 分钟**若仍未勾选 `已进对接群` 或 `已完成扫号/换绑核验`，主动弹窗/托盘气泡 + 提示音预警；
  - 支持对商品链接中的整点秒杀时间或福袋发放设置倒计时闹钟提醒。
