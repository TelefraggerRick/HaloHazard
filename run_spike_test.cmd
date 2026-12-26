@echo off
setlocal
cd /d "%~dp0"
if "%~1"=="" (
    ".venv\Scripts\python.exe" "tools\halo_spike_test.py" --channels R5 --gain 12
) else (
    ".venv\Scripts\python.exe" "tools\halo_spike_test.py" %*
)
