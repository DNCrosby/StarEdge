@echo off
rem Run StarEdge from source (after: py -3 -m venv .venv ^&^& .venv\Scripts\pip install -r requirements-windows.txt)
cd /d "%~dp0"
start "" .venv\Scripts\pythonw.exe -m staredge %*
