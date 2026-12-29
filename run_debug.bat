@echo off
cd /d "%~dp0"
echo === gesture-desk MVP (Interactive Debug Mode, starts in DRY-RUN) ===
echo Press 'd' in the preview window to switch DRY-RUN ^<^> LIVE.
echo Press '+' / '-' to shrink/expand cursor zone (more/less sensitive).
echo Press 'm' to drop a feedback marker into debug_events.jsonl.
echo Press 'r' to reload config.json live.
echo Press 'q' or Ctrl+Alt+K to exit.
echo.
.venv\Scripts\python.exe gesture_mvp.py --dry-run --diag
if errorlevel 1 pause
