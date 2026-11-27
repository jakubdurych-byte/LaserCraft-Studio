@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0\..\.."

echo ========================================================
echo  Building Standalone LaserCraft Studio for Windows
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

for /f "delims=" %%v in ('python -c "import lasercraft; print(lasercraft.__version__)"') do set APP_VER=%%v

where iscc >nul 2>&1
if %errorlevel%==0 (
    echo.
    echo Building Windows Installer via Inno Setup...
    iscc "/DMyAppVersion=%APP_VER%" packaging\windows\installer.iss
    echo Installer ready in dist\LaserCraftStudio-Setup-%APP_VER%.exe
) else (
    echo.
    echo [Optional] Install Inno Setup 6 (https://jrsoftware.org/isinfo.php)
    echo and re-run this script to generate LaserCraftStudio-Setup-%APP_VER%.exe.
)

echo.
echo Done!
pause
