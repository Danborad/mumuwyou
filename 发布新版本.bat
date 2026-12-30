@echo off
chcp 65001 >nul
cd /d "%~dp0"

set /p NEW_VER=请输入新版本号（例如 1.0.1）: 
if "%NEW_VER%"=="" (
  echo [提示] 版本号不能为空。
  pause
  exit /b 1
)

set /p NOTES=请输入更新说明（可留空）: 
if "%NOTES%"=="" (
  set "NOTES=Release v%NEW_VER%"
)

echo.
echo 即将打包并发布版本 v%NEW_VER% 到 GitHub Release...
python "%~dp0release.py" "%NEW_VER%" "%NOTES%"
if errorlevel 1 (
  echo.
  echo [失败] 发布流程出错，请检查上方信息。
  pause
  exit /b 1
)

echo.
echo [完成] 已成功发布 v%NEW_VER%。
pause
