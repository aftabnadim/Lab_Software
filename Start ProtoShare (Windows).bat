@echo off
rem Double-click to start ProtoShare (needs Python 3.9+ from python.org).
cd /d "%~dp0"
where py >nul 2>nul && (py -3 run_protoshare.py %* & goto :end)
where python >nul 2>nul && (python run_protoshare.py %* & goto :end)
echo.
echo Python was not found on this computer.
echo Either install Python from https://www.python.org/downloads/ (tick "Add python.exe to PATH"),
echo or download the ready-made ProtoShare-Windows.zip from the Releases page on GitHub.
echo.
pause
:end
