@echo off
REM Builds WLEDStreamerServer.exe - the web server as one file that runs on any
REM Windows PC or Windows Server WITHOUT Python installed.
REM Run this on any Windows machine that has Python, in the WLEDStreamer folder.
REM The result is WLEDStreamerServer.exe in this folder, next to install_server.ps1.

python -m pip install --upgrade pillow opencv-python pyinstaller yt-dlp icalendar recurring-ical-events tzdata
if errorlevel 1 goto :fail

python -m PyInstaller --noconfirm --onefile --noconsole --name WLEDStreamerServer ^
  --add-data "web;web" --add-data "animations;animations" --collect-submodules yt_dlp ^
  --collect-all icalendar --collect-all recurring_ical_events --collect-all x_wr_timezone --collect-data tzdata ^
  --hidden-import numpy --hidden-import cv2 ^
  --hidden-import hashlib --hidden-import shutil --hidden-import random --hidden-import traceback ^
  wled_server.py
if errorlevel 1 goto :fail

REM keep just one copy, next to install_server.ps1, and tidy PyInstaller's work folders
move /y dist\WLEDStreamerServer.exe . >nul
rmdir /s /q dist 2>nul
rmdir /s /q build 2>nul
del /q WLEDStreamerServer.spec 2>nul
echo.
echo Done: WLEDStreamerServer.exe (in this folder)
echo Next: copy WLEDStreamerServer.exe and install_server.ps1 to the server and run the installer.
echo (Double-clicking the .exe also works for a quick test - it runs with no window and shows a message.)
pause
exit /b 0

:fail
echo.
echo Build failed - see the messages above.
pause
exit /b 1
