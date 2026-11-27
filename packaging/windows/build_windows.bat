@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0\..\.."

echo ========================================================
echo  Building Standalone LaserCraft Studio 2.0 for Windows
echo ========================================================

if not exist ".venv\Scripts\python.exe" (
    echo Creating Python virtual environment...
    python -m venv .venv
)

call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt pyinstaller

echo.
echo Building standalone executable via PyInstaller...
pyinstaller --noconfirm --clean lasercraft.spec
if errorlevel 1 (
    echo ERROR: PyInstaller build failed!
    exit /b 1
)

echo.
echo Standalone portable app created at: dist\LaserCraftStudio\LaserCraftStudio.exe

where iscc >nul 2>&1
if %errorlevel%==0 (
    echo.
    echo Building Windows Installer via Inno Setup...
    iscc packaging\windows\installer.iss
    echo Installer ready in dist\LaserCraftStudio-Setup-2.0.0.exe
) else (
    echo.
    echo [Optional] Install Inno Setup 6 (https://jrsoftware.org/isinfo.php)
    echo and re-run this script to generate LaserCraftStudio-Setup-2.0.0.exe.
)

echo.
echo Done!
pause
