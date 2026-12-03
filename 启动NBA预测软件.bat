@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PY=d:\gemini\projects\football-predictor\.venv\Scripts\python.exe
if exist ".venv\Scripts\python.exe" set PY=.venv\Scripts\python.exe
echo 正在启动 NBA 量化预测控制台（http://127.0.0.1:8766）...
start "" "http://127.0.0.1:8766"
"%PY%" cli.py serve --port 8766
pause
