@echo off
setlocal
"%~dp0venv\Scripts\python.exe" -I "%~dp0start.py" %*
exit /b %errorlevel%
