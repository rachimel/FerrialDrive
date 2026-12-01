@echo off
rem 발표 서버를 켜고 기본 브라우저로 3차 발표를 연다. 창을 닫거나 Ctrl+C로 서버와 게임을 함께 끈다.
chcp 65001 >nul
cd /d "%~dp0..\.."
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" Tools\presentation_server\run.py %*
