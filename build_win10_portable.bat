@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8

echo ====================================================================
echo   直播中控防错工作台 v2.0 - Win10(64位) / Win11 绿色免安装版一键打包
echo ====================================================================
echo.

cd /d "%~dp0"

where python >nul 2>nul
if %ERRORLEVEL% neq 0 (
    echo [错误] 未检测到 Python，请先在打包机上安装 64位 Python 3.10 ~ 3.12 并勾选 Add to PATH。
    pause
    exit /b 1
)

echo [步骤 1/3] 检查并安装纯净依赖（PySide6 / requests / pyinstaller）...
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
if %ERRORLEVEL% neq 0 (
    echo [错误] 依赖安装失败，请检查网络连接或配置国内镜像源（如 -i https://pypi.tuna.tsinghua.edu.cn/simple）。
    pause
    exit /b 1
)

echo.
echo [步骤 2/3] 调用 build.py 执行 PyInstaller (--onedir --noconsole) 构建与插件自检...
python build.py
if %ERRORLEVEL% neq 0 (
    echo [错误] 打包或冻结自检未通过，请查看上方报错详情。
    pause
    exit /b 1
)

echo.
echo [步骤 3/3] 打包完成！输出目录：
echo   %~dp0dist\直播中控防错工作台\
echo   - 直播中控防错工作台.exe
echo   - 使用说明.txt
echo   - _internal\ (含 platforms\qwindows.dll 与 imageformats 图像插件)
echo.
echo 可直接将该文件夹压缩分发至任意未安装 Python 的 Win10 (64位) / Win11 电脑解压即用！
if "%CI%"=="" pause
exit /b 0
