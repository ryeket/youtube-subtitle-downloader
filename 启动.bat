@echo off
chcp 65001 >nul
title YouTube 字幕下载器

echo.
echo =======================================================
echo          YouTube 频道字幕下载器
echo =======================================================
echo.
echo   输入 YouTube 频道链接，自动下载该频道所有视频字幕。
echo   字幕会保存到 yt_subs 文件夹，按频道分目录存放。
echo   重复运行不会重复下载，只下载新增的视频。
echo.
echo   频道 URL 示例:
echo     https://www.youtube.com/@博主名
echo     https://www.youtube.com/@博主名/videos
echo.
echo =======================================================
echo.

set /p CHANNEL="请输入频道 URL: "

if "%CHANNEL%"=="" (
    echo 未输入 URL，按任意键退出...
    pause >nul
    exit /b
)

echo.
echo 开始下载...
echo.

python download_subs.py "%CHANNEL%"

echo.
echo =======================================================
echo   下载完成！字幕文件在 yt_subs 文件夹中。
echo =======================================================
echo.
pause
