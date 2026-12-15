@echo off
rem Start Vektor with a console window so you can see errors.
cd /d "%~dp0"
python -m vektor %*
pause
