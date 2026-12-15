@echo off
rem Start Vektor from this folder (its window and a tray icon). Needs Python 3.10 or newer from python.org.
rem The first run installs pywebview (requirements.txt) so Vektor gets its own window.
cd /d "%~dp0"
where python >nul 2>nul || (echo Python isn't installed or isn't on PATH. Get it from python.org, or use the Vektor installer. & pause & exit /b 1)
python -c "import webview, clr_loader" >nul 2>nul
if errorlevel 1 (
  echo Setting up Vektor's window support. This happens once and takes a minute...
  python -m pip install --user --disable-pip-version-check -r requirements.txt
  if errorlevel 1 (
    echo.
    echo That didn't install, so Vektor will open in a Chrome or Edge window instead.
    timeout /t 8 >nul
  )
)
echo Starting Vektor...
where pythonw >nul 2>nul && (start "" pythonw -m vektor %*) || (start "" python -m vektor %*)
