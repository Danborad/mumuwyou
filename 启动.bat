@echo off
chcp 65001 >nul
cd /d "%~dp0"
python -c "import PIL, customtkinter" >nul 2>nul
if errorlevel 1 (
  echo [提示] 检测到缺少依赖库（pillow / customtkinter），正在提示安装...
  echo 请在命令行执行: pip install -r "%~dp0requirements.txt"
  pause
  exit /b 1
)
where pythonw >nul 2>nul
if %errorlevel%==0 (
  start "" pythonw "%~dp0mumu_gui.py"
) else (
  start "" python "%~dp0mumu_gui.py"
)
