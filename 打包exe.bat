@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo [1/2] 检查 Python 与打包依赖...
python -c "import PIL, customtkinter, PyInstaller" >nul 2>nul
if errorlevel 1 (
  echo.
  echo [提示] 缺少运行或打包依赖，请先执行以下命令安装：
  echo   pip install -r "%~dp0requirements.txt" pyinstaller
  echo   （若使用 uv：uv pip install -r "%~dp0requirements.txt" pyinstaller）
  echo.
  pause
  exit /b 1
)

echo [2/2] 正在打包单文件无黑框 exe...
pyinstaller --noconfirm --clean --onefile --windowed ^
  --name "无忧计划MuMu批量助手" ^
  --icon "%~dp0app.ico" ^
  --add-data "%~dp0app.ico;." ^
  --collect-all customtkinter ^
  --hidden-import PIL._tkinter_finder ^
  --distpath "%~dp0dist" ^
  --workpath "%~dp0_build" ^
  --specpath "%~dp0_build" ^
  "%~dp0mumu_gui.py"

if errorlevel 1 (
  echo.
  echo [失败] 打包出错，请查看上方报错信息。
  pause
  exit /b 1
)

echo.
echo [完成] 已生成: "%~dp0dist\无忧计划MuMu批量助手.exe"
pause
