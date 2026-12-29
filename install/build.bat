@echo off
chcp 65001 > nul
rem Сборка в dist\v<версия>: папка FlowerGraph, архив и установщик, если есть Inno Setup.
cd /d "%~dp0.."
if not exist .venv\Scripts\python.exe (
    echo Нет .venv: сначала запустите setup_venv.bat
    exit /b 1
)
for /f "tokens=2 delims='" %%v in ('findstr /b /c:"APP_VERSION = " ui\main_window.py') do set VER=%%v
set OUT=dist\v%VER%

.venv\Scripts\python -m PyInstaller FlowerGraph.spec --clean --noconfirm --distpath %OUT%
if errorlevel 1 exit /b 1
.venv\Scripts\python -c "import shutil; shutil.make_archive(r'%OUT%\FlowerGraph_%VER%_portable', 'zip', r'%OUT%', 'FlowerGraph')"
if errorlevel 1 exit /b 1

set ISCC="%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if exist %ISCC% %ISCC% /Qp /DAppVersion=%VER% install\flowergraph_setup.iss
echo.
echo Готово: %OUT%
