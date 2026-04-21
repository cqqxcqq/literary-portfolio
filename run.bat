@echo off
:: Navigate to the script's directory
cd /d "%~dp0"

:: Open the browser immediately (it might take a second for the server to spin up, so you might need to refresh if it's too fast, but usually it's fine)
start http://127.0.0.1:5000

:: Run the Flask app using the virtual environment's Python
"literary\Scripts\python.exe" "literary-portfolio\app.py"

:: Keep window open if it crashes
pause