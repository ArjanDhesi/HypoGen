@echo off
rem HypoGen launcher (Windows). Uses the Python recorded by `python -m hypogen.cli setup`,
rem else .venv, else python on PATH. Usage: .\hg.cmd <command> [args]   e.g. .\hg.cmd serve
setlocal
set "HG_ROOT=%~dp0"
set "PY="
if exist "%HG_ROOT%.hypogen-python" set /p PY=<"%HG_ROOT%.hypogen-python"
if not defined PY if exist "%HG_ROOT%.venv\Scripts\python.exe" set "PY=%HG_ROOT%.venv\Scripts\python.exe"
if not defined PY set "PY=python"
set "PYTHONPATH=%HG_ROOT%;%PYTHONPATH%"
"%PY%" -m hypogen.cli %*
exit /b %ERRORLEVEL%
