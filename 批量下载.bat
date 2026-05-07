@echo off
chcp 65001 >nul
title YouTube 多频道并行字幕下载器

echo.
echo =======================================================
echo       YouTube 多频道并行字幕下载器
echo =======================================================
echo.
echo   本程序会同时下载 channels.txt 中所有频道的字幕。
echo   已下载的视频会自动跳过，只下载新增的视频。
echo   运行完成后会自动标记 [OK] / [FAIL]。
echo.
echo   使用前请先编辑 channels.txt，添加你喜欢的频道！
echo   （# 号开头是注释行，用来写频道名称）
echo.
echo =======================================================
echo.
echo   选项：
echo     [1] 默认 3 个频道同时下载
echo     [2] 5 个频道同时下载（带宽大推荐）
echo     [3] 自定义并发数
echo     [4] 不用 cookie（不登录）
echo     [0] 退出
echo.

set /p CHOICE="请选择 [1]: "

if "%CHOICE%"=="" set CHOICE=1
if "%CHOICE%"=="0" exit /b

set PARALLEL=3
set EXTRA_ARGS=

if "%CHOICE%"=="1" set PARALLEL=3
if "%CHOICE%"=="2" set PARALLEL=5
if "%CHOICE%"=="3" (
    set /p PARALLEL="请输入并发数: "
)
if "%CHOICE%"=="4" (
    set PARALLEL=3
    set EXTRA_ARGS=--no-cookies
)

echo.
echo 并发数: %PARALLEL% 个频道
if not "%EXTRA_ARGS%"=="" echo 额外参数: %EXTRA_ARGS%
echo 开始下载...
echo.

python run_parallel.py --parallel %PARALLEL% %EXTRA_ARGS%

echo.
echo =======================================================
echo   下载完成！字幕在 yt_subs 文件夹中。
echo   可重新运行本程序来下载新增视频。
echo =======================================================
echo.
pause
