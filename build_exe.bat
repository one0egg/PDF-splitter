@echo off
setlocal

where python >nul 2>nul
if errorlevel 1 (
    echo Python is not available in Command Prompt.
    echo Please install Python from python.org, then reopen Command Prompt and try again.
    pause
    exit /b 1
)

echo Creating virtual environment...
python -m venv .venv
call .venv\Scripts\activate

echo Upgrading pip...
python -m pip install --upgrade pip

echo Installing dependencies...
pip install -r requirements.txt

echo Building EXE with oneegg publisher metadata...
python -m PyInstaller --noconfirm --clean --onefile --windowed --name DrawingSplitter --version-file version.txt drawing_splitter.py

echo.
echo Build complete.
echo EXE location:
echo dist\DrawingSplitter.exe
pause
