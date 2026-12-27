"""一键可重复执行的绿色便携版构建与完整性校验脚本 (`build.py`)。

执行流程：
1. 清理历史 `build/` 与 `dist/直播中控防错工作台/` 目录；
2. 调用 PyInstaller 基于 `LiveControlDesk.spec` 构建 `--onedir` + `--noconsole` 免安装绿色文件夹；
3. 在 `dist/直播中控防错工作台/` 同级自动生成简明易懂的 `使用说明.txt`；
4. 严格核查：
   - 可执行文件（Windows 下为 `直播中控防错工作台.exe`）是否存在；
   - `platforms/` 平台插件（Windows 下必含 `qwindows.dll`）与 `imageformats/` 图像插件是否完整；
   - 运行冻结二进制 `--self-test` 冒烟自检，验证 `data/app.db`、`data/config.json` 与 `直播中控归档/`
     均创建在 `.exe` 同级外部目录（绝不误写入 `_internal`），随后清理自检临时数据，保持交付目录干净。
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

APP_NAME = "直播中控防错工作台"

USAGE_GUIDE_TEXT = """====================================================================
              直播中控防错工作台 v2.0 — 免安装绿色版使用说明
====================================================================

一、【启动方式（免安装）】
1. 本软件为兼容 Windows 10 (64位) / Windows 11 的免安装绿色便携版，无需安装 Python。
2. 请将整个【直播中控防错工作台】文件夹完整解压到任意位置（如桌面或 D 盘），
   直接双击【直播中控防错工作台.exe】即可运行。
   ⚠️ 注意：请勿把 .exe 单独拖出文件夹运行，保持 _internal 目录与 .exe 在同一目录。

二、【数据存储与备份迁移】
软件首次启动后，会在 .exe 同级外部目录自动创建以下两个文件夹：
  • ./data/app.db       —— 本地数据库（保存品牌常驻档案库与历史排班配置）
  • ./data/config.json  —— 本地设置文件（保存 API Key、模型名称、代理地址等）
  • ./data/error.log    —— 异常诊断日志（仅在发生异常时生成）
  • ./直播中控归档/     —— 自动为“归我负责”的场次生成本地归档目录，内含：
                           1) 本场配置总表.txt
                           2) 本场直播话术.txt
需要换电脑或备份数据时，直接复制整个【直播中控防错工作台】文件夹即可无缝迁移！

三、【纯手动模式 vs Gemini AI 智能模式】
1. 纯手动离线模式（无需配置 API Key、断网亦可用）：
   - 点击顶部【📦 品牌常驻档案库】维护品牌的发链接预设、新老货盘预设与“换绑高危”提醒；
   - 点击【+ 手动新增排班】创建排班，系统自动运行“同房间同品牌连播合并”与“扫号红绿灯”计算；
   - 在右侧详情卡片手工编辑【链接与秒杀列表】【福袋规则】【直播话术】并一键同步本地 TXT。

2. Gemini AI 智能模式（推荐）：
   - 第一步：点击右上角【⚙️ 设置】，填入 Gemini API Key，模型默认 `gemini-2.5-flash`；
             若国内网络无法直连 Google，请在“网络代理地址”填入本地代理（如 http://127.0.0.1:7890），
             点击【🔌 测试 API 连接】确认畅通后保存。
   - 第二步（排班图识别）：点击【📸 AI 导入排班图】，按 Ctrl+V 直接粘贴排班表截图并选定归属日期，
             在弹出的预览表格中双击修正文字、按直播间一键勾选【✓ 归我负责】，点击【确认导入】。
   - 第三步（微信聊天解析）：点击【💬 AI 解析聊天文本】，粘贴微信群甲方发来的多段乱序消息，
             在左右对照框核对拆解出的链接ID/秒杀、福袋、直播话术，选择“追加”或“覆盖”后点击【确认填入】。
====================================================================
"""


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    project_root = Path(__file__).resolve().parent
    spec_path = project_root / "LiveControlDesk.spec"
    build_dir = project_root / "build"
    dist_dir = project_root / "dist" / APP_NAME

    print(f"[1/4] 清理旧的构建缓存: {build_dir} & {dist_dir}")
    if build_dir.exists():
        shutil.rmtree(build_dir)
    if dist_dir.exists():
        shutil.rmtree(dist_dir)

    print("[2/4] 开始执行 PyInstaller (--onedir --noconsole) 打包...")
    sub_env = os.environ.copy()
    sub_env["PYTHONUTF8"] = "1"
    sub_env["PYTHONIOENCODING"] = "utf-8"
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        str(spec_path),
    ]
    subprocess.run(cmd, cwd=str(project_root), env=sub_env, check=True)

    if not dist_dir.exists():
        raise RuntimeError(f"打包目录未生成: {dist_dir}")

    # 生成同级 使用说明.txt（Windows 记事本友好的 UTF-8 CRLF）
    guide_path = dist_dir / "使用说明.txt"
    guide_path.write_text(USAGE_GUIDE_TEXT.replace("\r\n", "\n").replace("\n", "\r\n"), encoding="utf-8")
    print(f"[3/4] 已生成同级说明文档: {guide_path}")

    # 核查关键产物与 Qt 插件完整性
    is_win = platform.system().lower().startswith("win")
    exe_name = f"{APP_NAME}.exe" if is_win else APP_NAME
    exe_path = dist_dir / exe_name
    if not exe_path.exists():
        raise RuntimeError(f"找不到主程序可执行文件: {exe_path}")

    internal_dir = dist_dir / "_internal"
    if not internal_dir.exists():
        raise RuntimeError(f"找不到 PyInstaller _internal 依赖目录: {internal_dir}")

    platform_files = list(internal_dir.rglob("*platforms/*"))
    imageformat_files = list(internal_dir.rglob("*imageformats/*"))
    print(f"      已收集 platforms 插件数: {len(platform_files)}, imageformats 插件数: {len(imageformat_files)}")

    if not platform_files:
        raise RuntimeError("未在打包产物中检测到 Qt platforms 插件目录！")
    if not imageformat_files:
        raise RuntimeError("未在打包产物中检测到 Qt imageformats 图像插件目录！")

    if is_win:
        qwindows_matches = [p for p in platform_files if p.name.lower() == "qwindows.dll"]
        if not qwindows_matches:
            raise RuntimeError("严重错误：缺少 platforms/qwindows.dll，在纯净版 Win10 上将无法启动！")
        print(f"      ✓ 已确认包含 Win10/11 平台插件: {qwindows_matches[0].relative_to(dist_dir)}")

    # 执行冻结态冒烟自检（无头环境开启 offscreen 渲染）
    print("[4/4] 运行冻结二进制 --self-test 核验外部路径与图像编码插件...")
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if not is_win or env.get("CI") == "true":
        env.setdefault("QT_QPA_PLATFORM", "offscreen")
    subprocess.run([str(exe_path), "--self-test"], cwd=str(dist_dir), env=env, check=True)

    # 校验自检生成的数据确实在 dist/直播中控防错工作台/ 外层，而非 _internal 内部
    outer_data = dist_dir / "data"
    outer_archive = dist_dir / "直播中控归档"
    inner_data = internal_dir / "data"
    if inner_data.exists():
        raise RuntimeError(f"路径违规：数据被写入了 _internal 内部 ({inner_data})！")
    if not (outer_data / "app.db").exists() or not (outer_data / "config.json").exists():
        raise RuntimeError("自检未在外层目录生成 data/app.db 或 data/config.json！")

    # 清理自检产生的临时空库，确保交付给用户的绿色版首次打开干干净净
    shutil.rmtree(outer_data, ignore_errors=True)
    shutil.rmtree(outer_archive, ignore_errors=True)

    total_files = sum(1 for _ in dist_dir.rglob("*") if _.is_file())
    total_size_mb = sum(f.stat().st_size for f in dist_dir.rglob("*") if f.is_file()) / (1024 * 1024)
    print(
        f"\n✅ 绿色免安装文件夹构建与自检全部通过！\n"
        f"   输出目录：{dist_dir}\n"
        f"   主程序  ：{exe_path.name}\n"
        f"   说明文件：{guide_path.name}\n"
        f"   文件总数：{total_files} 个（总大小 {total_size_mb:.1f} MB）"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
